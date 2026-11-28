"""
A real MongoDB for the data-layer tests. Nothing here is mocked: tenant isolation is a property of
queries, validators and indexes, and only the server evaluates those.

Where the database comes from, in order:
  1. TEST_MONGODB_URI   a replica set the caller owns (a CI service, `scripts/dev-mongo.sh`)
  2. MONGOD_BIN or PATH  a throwaway single-node replica set started here on a free port and deleted
                         afterwards (what a laptop without a running database uses)
If neither exists the database tests are skipped locally and fail under CI: a skipped isolation suite
must never read as a green one.

Tests read TEST_MONGODB_URI only. MONGODB_URI (the app's own setting, often a real Atlas cluster) is
blanked by conftest.py, and hosted-cluster URIs are refused here, because these tests delete data.
"""

import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pymongo import MongoClient

# A test run deletes databases it created. Pointing it at a hosted cluster is never what anyone meant.
_HOSTED_MARKERS = ("mongodb+srv://", ".mongodb.net", ".cosmos.azure.com", ".docdb.amazonaws.com")
ALLOW_REMOTE = "TEST_MONGODB_ALLOW_REMOTE"


@dataclass
class RunningMongo:
    uri: str
    proc: "subprocess.Popen[bytes] | None" = None
    workdir: Path | None = None

    @property
    def spawned(self) -> bool:
        return self.proc is not None

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.workdir is not None:
            shutil.rmtree(self.workdir, ignore_errors=True)


def refuse_hosted(uri: str) -> None:
    """Never echo the URI: it can carry credentials."""
    if os.environ.get(ALLOW_REMOTE) == "1":
        return
    lowered = uri.lower()
    if any(marker in lowered for marker in _HOSTED_MARKERS):
        raise RuntimeError(
            "TEST_MONGODB_URI looks like a hosted cluster and the tests delete data. Use a local "
            f"replica set, or set {ALLOW_REMOTE}=1 if this is a cluster used only for tests."
        )


def acquire() -> RunningMongo | None:
    uri = os.environ.get("TEST_MONGODB_URI")
    if uri:
        refuse_hosted(uri)
        return RunningMongo(uri=uri)
    binary = os.environ.get("MONGOD_BIN") or shutil.which("mongod")
    if binary and Path(binary).is_file():
        return start_replica_set(binary)
    return None


def start_replica_set(binary: str) -> RunningMongo:
    port = _free_port()
    workdir = Path(tempfile.mkdtemp(prefix="showbug-test-mongo-"))
    data = workdir / "data"
    data.mkdir()
    log = workdir / "mongod.log"
    proc = subprocess.Popen(
        [
            binary,
            "--replSet",
            "rs0",
            "--port",
            str(port),
            "--bind_ip",
            "127.0.0.1",
            "--dbpath",
            str(data),
            "--logpath",
            str(log),
            "--nounixsocket",
            "--wiredTigerCacheSizeGB",
            "0.25",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    running = RunningMongo(
        uri=f"mongodb://127.0.0.1:{port}/?replicaSet=rs0", proc=proc, workdir=workdir
    )
    try:
        # directConnection: the set does not exist yet, so there is nothing to discover.
        client: MongoClient[Any] = MongoClient(
            f"mongodb://127.0.0.1:{port}/?directConnection=true", serverSelectionTimeoutMS=1000
        )
        try:
            _wait(lambda: client.admin.command("ping"), "mongod to accept connections", running)
            client.admin.command(
                "replSetInitiate",
                {"_id": "rs0", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]},
            )
            _wait(
                lambda: client.admin.command("hello").get("isWritablePrimary"),
                "the replica set to elect a primary",
                running,
            )
        finally:
            client.close()
    except BaseException:
        running.stop()
        raise
    return running


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait(
    check: Callable[[], object], what: str, running: RunningMongo, timeout: float = 60
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        if running.proc is not None and running.proc.poll() is not None:
            raise RuntimeError(
                f"mongod exited (code {running.proc.returncode}) while waiting for {what}"
            )
        try:
            if check():
                return
        except Exception:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"timed out waiting for {what}")
        time.sleep(0.2)
