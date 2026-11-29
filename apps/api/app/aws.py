"""
boto3 clients, made one at a time. `boto3.client` makes them from boto3's default session, which is not
thread-safe, and they are made in worker threads (S3 and STS in app/storage/s3.py, SES in app/mail/sender.py).
"""

import threading
from typing import Any

import boto3

_lock = threading.Lock()


def client(service: str, **options: Any) -> Any:
    with _lock:
        return boto3.client(service, **options)
