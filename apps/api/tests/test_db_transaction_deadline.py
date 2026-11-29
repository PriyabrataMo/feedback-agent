"""
`Mongo.transaction` has a deadline, retries included (app/db/client.py). PyMongo by itself retries a transient
failure for two minutes, so a request made while MongoDB is unreachable would hang that long before its 503.
"""

import asyncio
import time

import pytest
from pymongo.errors import OperationFailure

from app.db import Mongo, Unavailable
from app.db import client as db_client


async def test_a_transaction_that_keeps_failing_gives_up_at_its_deadline(
    db: Mongo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db_client, "TRANSACTION_TIMEOUT", 0.5, raising=False)
    tries = 0

    async def always_transient(_tx: object) -> None:
        nonlocal tries
        tries += 1
        raise OperationFailure("busy", 112, {"errorLabels": ["TransientTransactionError"]})

    started = time.monotonic()
    with pytest.raises(Unavailable):
        async with asyncio.timeout(5):  # without a deadline it would go on for two minutes
            await db.transaction(always_transient)
    assert tries > 1  # it was retried, as before
    assert time.monotonic() - started < 2
