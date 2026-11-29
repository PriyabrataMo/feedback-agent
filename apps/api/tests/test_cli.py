"""
`python -m app.cli`, the operator commands. `gen-key` is what docs/tenancy.md and scripts/env_check.py tell an
operator to run for a new SECRETS_KEY, so it must exist, print only a key the secret box accepts, and need
nothing: no settings, no database.
"""

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

from app.tenancy.secretbox import SecretBox

API_DIR = Path(__file__).resolve().parents[1]


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    # No MONGODB_URI and a SECRETS_KEY that is not a key: a command that read either would fail or connect.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MONGODB", "SECRETS_KEY"))}
    env |= {
        "APP_ENV": "production",
        "SECRETS_KEY": "not-a-key",
        "MONGODB_URI": "mongodb://192.0.2.1:9",
    }
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_gen_key_prints_one_new_key_the_secret_box_accepts_and_nothing_else():
    first, second = run_cli("gen-key"), run_cli("gen-key")
    for done in (first, second):
        assert done.returncode == 0, done.stderr
        assert done.stderr == ""
        assert done.stdout.endswith("\n") and done.stdout.count("\n") == 1
    key = first.stdout.strip()
    Fernet(key)  # raises on anything that is not url-safe base64 of 32 bytes
    box = SecretBox([key])
    sealed = box.seal("lin_api_x", context="org/prj/sink")
    assert box.open(sealed, context="org/prj/sink") == "lin_api_x"
    assert key != second.stdout.strip()


def test_an_unknown_command_prints_the_usage_with_gen_key_in_it():
    done = run_cli("reencrypt")
    assert done.returncode == 1
    assert "gen-key" in done.stderr
