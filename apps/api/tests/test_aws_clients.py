"""
boto3 makes clients from one default session, which is not thread-safe, and the API makes them in worker
threads: the S3 adapter, STS for a customer's bucket and SES can each make one at the same moment (app/aws.py).
"""

import threading
import time
from types import SimpleNamespace
from typing import Any

import boto3
import pytest

from app.mail.sender import Email, SesSender
from app.storage.s3 import ByobConfig, S3Storage, _make_s3_client


def test_clients_are_made_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    lock, inside, most = threading.Lock(), 0, 0

    def slow_client(service: str, **_: Any) -> Any:
        nonlocal inside, most
        with lock:
            inside += 1
            most = max(most, inside)
        time.sleep(0.05)  # about as long as boto3 takes to load a service model
        with lock:
            inside -= 1
        return SimpleNamespace(
            send_email=lambda **_: {"MessageId": "m1"},
            assume_role=lambda **_: {
                "Credentials": {
                    "AccessKeyId": "a",
                    "SecretAccessKey": "s",
                    "SessionToken": "t",
                    "Expiration": time.time() + 900,
                }
            },
        )

    monkeypatch.setattr(boto3, "client", slow_client)
    ses = SesSender("noreply@example.com", region="eu-west-1")
    byob = S3Storage.byob(
        ByobConfig(
            bucket="b", region="eu-west-1", role_arn="arn:aws:iam::1:role/r", external_id="x"
        )
    )
    makers = [
        lambda: _make_s3_client(region="eu-west-1", endpoint_url=None),
        lambda: ses._send(Email("a@example.com", "s", "t", "<p>t</p>")),
        byob._client_provider,
    ]
    threads = [threading.Thread(target=make) for make in makers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most == 1
