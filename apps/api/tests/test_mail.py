"""
Invitation email (app/mail): the outbox job written with the invite, the worker that sends it once, retries,
the limits on sending, the message itself, and the providers.

The database is real and so is the worker (`run_once` drives it). Only the provider is a fake: `email` records
what it was asked to send, and fails when a test tells it to.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import httpx
import pytest
import pytest_asyncio
from app_kit import (
    RecordingEmail,
    RecordingWorker,
    api_client,
    assert_error,
    bearer,
    make_app,
    make_settings,
    services_for,
)
from botocore.exceptions import EndpointConnectionError
from botocore.stub import Stubber
from tenancy_kit import ManualClock, World, add_member

from app.db import DuplicateKey, Mongo
from app.integrations.queue import Queue
from app.integrations.worker import DeliveryWorker
from app.mail import jobs as mail_jobs
from app.mail.invite import invite_email
from app.mail.sender import Email, EmailError, LogSender, SesSender, build_sender
from app.routes import dashboard, tokens
from app.state import Services, settings_problems

PAT = "pat@example.com"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_app(services, dashboard.router)) as http:
        yield http


def mail_worker(services: Services, owner: str = "w1") -> DeliveryWorker:
    """The real worker. Mail needs no HTTP client, so this one refuses every request."""
    transport = httpx.MockTransport(lambda _request: httpx.Response(500))
    return DeliveryWorker(services, client=httpx.AsyncClient(transport=transport), owner=owner)


def invites_url(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/invites"


async def invite(client: httpx.AsyncClient, world: World, address: str = PAT) -> dict[str, Any]:
    response = await client.post(
        invites_url(world), json={"email": address, "role": "member"}, headers=bearer(world.a.token)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def job_of(world: World, invite_id: str) -> dict[str, Any]:
    job = await world.raw["email_jobs"].find_one({"invite_id": invite_id})
    assert job is not None
    return job


async def listed(
    client: httpx.AsyncClient, world: World, token: str | None = None
) -> dict[str, dict[str, Any]]:
    """What the Members page is given, by invite id (the seeded tenant has an invite of its own)."""
    response = await client.get(invites_url(world), headers=bearer(token or world.a.token))
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()["invites"]}


# --- the outbox -------------------------------------------------------------------------------------


async def test_an_invite_and_its_email_job_are_written_together(
    client: httpx.AsyncClient, world: World, worker: RecordingWorker, email: RecordingEmail
) -> None:
    created = await invite(client, world)

    assert created["emailStatus"] == "queued"
    job = await job_of(world, created["id"])
    assert (job["to"], job["status"], job["attempts"], job["kind"]) == (PAT, "pending", 0, "invite")
    assert job["key"] == f"invite:{created['id']}"
    assert job["token_enc"].startswith("v1:") and created["token"] not in str(job)  # sealed
    assert email.sent == []  # the request sends nothing: the worker does
    assert worker.wakes == 1  # and is told there is work


async def test_a_refused_email_refuses_the_invite_and_changes_nothing(
    client: httpx.AsyncClient, world: World
) -> None:
    first = await invite(client, world)
    again = await client.post(
        invites_url(world), json={"email": PAT, "role": "admin"}, headers=bearer(world.a.token)
    )

    assert_error(again, 429, "rate_limited")
    assert 1 <= int(again.headers["retry-after"]) <= 60
    # The refused invite did not revoke the first one, add a row or leave a job behind.
    assert await world.raw["invites"].count_documents({"email_lc": PAT}) == 1
    stored = await world.raw["invites"].find_one({"_id": first["id"]})
    assert stored["status"] == "pending"
    assert await world.raw["email_jobs"].count_documents({}) == 1
    assert await world.raw["audit_events"].count_documents({"action": "invite.created"}) == 1


async def test_one_job_per_invite_is_enforced_by_the_database(
    client: httpx.AsyncClient, world: World, services: Services
) -> None:
    created = await invite(client, world)
    job = await job_of(world, created["id"])
    copy = {k: v for k, v in job.items() if k not in ("_id", "org_id")} | {"_id": "eml_copy"}

    with pytest.raises(DuplicateKey):
        await services.mongo.org(world.a.org).coll("email_jobs").insert_one(copy)


async def test_the_sealed_link_is_hidden_from_ordinary_reads(
    client: httpx.AsyncClient, world: World, services: Services
) -> None:
    created = await invite(client, world)
    jobs = services.mongo.org(world.a.org).coll("email_jobs")

    assert "token_enc" not in await jobs.find_one(
        {"_id": (await job_of(world, created["id"]))["_id"]}
    )
    assert all("token_enc" not in row for row in await jobs.find({}, limit=10))


# --- the worker sends once --------------------------------------------------------------------------


async def test_the_worker_sends_the_email_once_and_drops_the_link(
    client: httpx.AsyncClient, world: World, services: Services, email: RecordingEmail
) -> None:
    created = await invite(client, world)
    worker = mail_worker(services)

    assert await worker.run_once()
    [sent] = email.sent
    assert sent.to == PAT
    assert sent.subject == "owner@alpha.example invited you to join Org org_alpha on Showbug"
    assert created["url"] in sent.text and created["url"] in sent.html
    job = await job_of(world, created["id"])
    assert (job["status"], job["message_id"], job["lease_owner"]) == ("succeeded", "msg-1", None)
    assert "token_enc" not in job  # nothing left that could be replayed
    row = (await listed(client, world))[created["id"]]
    assert (row["status"], row["emailStatus"]) == ("pending", "sent")

    assert not await worker.run_once()  # nothing left to claim
    assert len(email.sent) == 1


async def test_a_worker_that_lost_its_lease_cannot_send_again(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    await invite(client, world)
    queue = Queue(services.mongo, "email_queue", "email_jobs")
    taken = await queue.claim("slow", clock.now())
    assert taken is not None and taken["attempts"] == 1
    assert await queue.claim("other", clock.now()) is None  # leased: nobody else may take it

    clock.advance(minutes=6)  # the slow worker's lease runs out
    assert await mail_worker(services, "fast").run_once()
    assert len(email.sent) == 1

    await mail_jobs.process(services, taken, "slow")  # it wakes up late with its old claim
    assert len(email.sent) == 1


async def test_a_running_worker_sends_mail_without_being_asked(
    client: httpx.AsyncClient, world: World, services: Services, email: RecordingEmail
) -> None:
    worker = mail_worker(services)
    await worker.start()
    try:
        await invite(client, world)
        worker.wake()
        for _ in range(100):
            if email.sent:
                break
            await asyncio.sleep(0.05)
        assert len(email.sent) == 1
    finally:
        await worker.stop()


async def test_shutdown_hands_a_mail_lease_back(
    client: httpx.AsyncClient, world: World, services: Services, clock: ManualClock
) -> None:
    created = await invite(client, world)
    queue = Queue(services.mongo, "email_queue", "email_jobs")
    taken = await queue.claim("w1", clock.now())
    assert taken is not None

    assert await queue.release("w1", [taken["_id"]], clock.now()) == 1
    job = await job_of(world, created["id"])
    assert (job["status"], job["lease_owner"]) == ("pending", None)


# --- failures ---------------------------------------------------------------------------------------


async def test_a_transient_failure_is_retried_later_and_then_sent(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    created = await invite(client, world)
    email.fail_next(EmailError("SES ThrottlingException", retryable=True))
    worker = mail_worker(services)

    assert await worker.run_once()
    job = await job_of(world, created["id"])
    assert (job["status"], job["attempts"], job["last_error"]) == (
        "pending",
        1,
        "SES ThrottlingException",
    )
    assert job["next_attempt_at"] > clock.now() and job["token_enc"]  # still has its link to send
    assert (await listed(client, world))[created["id"]]["emailStatus"] == "queued"
    assert not await worker.run_once()  # not due yet

    clock.advance(minutes=1)
    assert await worker.run_once()
    assert len(email.sent) == 1
    job = await job_of(world, created["id"])
    assert (job["status"], job["attempts"], job["last_error"]) == ("succeeded", 2, None)


async def test_a_permanent_failure_fails_the_invite_and_resend_recovers_it(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    first = await invite(client, world)
    email.fail_next(EmailError("SES MessageRejected", retryable=False))
    worker = mail_worker(services)

    assert await worker.run_once()  # no retries for what will fail the same way again
    job = await job_of(world, first["id"])
    assert (job["status"], job["attempts"], job["last_error"]) == ("dead", 1, "SES MessageRejected")
    assert "token_enc" not in job
    assert (await listed(client, world))[first["id"]]["emailStatus"] == "failed"
    assert email.sent == []

    resend = f"{invites_url(world)}/{first['id']}/resend"
    owner = bearer(world.a.token)
    assert_error(await client.post(resend, headers=owner), 429, "rate_limited")  # too soon

    clock.advance(seconds=61)
    second = await client.post(resend, headers=owner)
    assert second.status_code == 201, second.text
    new = second.json()
    assert (
        new["id"] != first["id"] and new["emailStatus"] == "queued" and new["url"] != first["url"]
    )
    assert_error(await client.get(f"/api/v1/invites/{first['token']}"), 404, "not_found")
    assert (await client.get(f"/api/v1/invites/{new['token']}")).status_code == 200

    assert await worker.run_once()
    [sent] = email.sent
    assert new["url"] in sent.text
    rows = await listed(client, world)
    assert (
        rows[new["id"]]["emailStatus"] == "sent" and first["id"] not in rows
    )  # the old one is gone
    resent = await world.raw["audit_events"].find_one({"action": "invite.resent"})
    assert resent["target"] == {"invite_id": new["id"]}


async def test_retries_run_out_and_the_invite_shows_failed(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    created = await invite(client, world)
    email.fail_next(EmailError("SES unreachable", retryable=True), times=mail_jobs.MAX_ATTEMPTS)
    worker = mail_worker(services)

    for _ in range(mail_jobs.MAX_ATTEMPTS):
        clock.advance(hours=1)
        assert await worker.run_once()

    job = await job_of(world, created["id"])
    assert (job["status"], job["attempts"]) == ("dead", mail_jobs.MAX_ATTEMPTS)
    assert "token_enc" not in job and email.sent == []
    assert (await listed(client, world))[created["id"]]["emailStatus"] == "failed"
    clock.advance(hours=1)
    assert not await worker.run_once()  # a dead job is not tried again


async def test_an_unexpected_error_in_the_sender_still_counts_as_an_attempt(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    created = await invite(client, world)
    email.fail_next(
        RuntimeError(f"a bug that quotes {created['token']}"), times=mail_jobs.MAX_ATTEMPTS
    )
    worker = mail_worker(services)

    assert await worker.run_once()
    job = await job_of(world, created["id"])
    # Only the kind of error is kept: what a bug says can quote anything, the link included.
    assert (job["status"], job["attempts"], job["last_error"]) == (
        "pending",
        1,
        "internal error: RuntimeError",
    )
    assert created["token"] not in str(job)

    for _ in range(mail_jobs.MAX_ATTEMPTS - 1):  # it ends instead of being picked up for ever
        clock.advance(hours=1)
        assert await worker.run_once()
    assert (await job_of(world, created["id"]))["status"] == "dead"


async def test_a_revoked_or_replaced_invite_is_never_emailed(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    owner = bearer(world.a.token)
    revoked = await invite(client, world, "gone@example.com")
    await client.delete(f"{invites_url(world)}/{revoked['id']}", headers=owner)
    replaced = await invite(client, world)
    clock.advance(seconds=61)
    current = await invite(client, world)  # replaces the one before it

    worker = mail_worker(services)
    assert await worker.run_once() and await worker.run_once() and await worker.run_once()

    assert [mail.to for mail in email.sent] == [PAT] and current["url"] in email.sent[0].text
    for gone in (revoked, replaced):
        job = await job_of(world, gone["id"])
        assert job["status"] == "cancelled" and "token_enc" not in job


# --- who may resend, and how often ------------------------------------------------------------------


async def test_resend_needs_an_admin_and_stays_inside_the_org(
    client: httpx.AsyncClient, world: World
) -> None:
    created = await invite(client, world)
    member = await add_member(world.raw, world.a, "member")
    resend = f"{invites_url(world)}/{created['id']}/resend"

    assert_error(await client.post(resend, headers=bearer(member.token)), 403, "forbidden")
    assert_error(await client.post(resend), 401, "unauthenticated")
    theirs = await world.raw["invites"].find_one({"org_id": world.b.org_id})
    other = f"{invites_url(world)}/{theirs['_id']}/resend"
    assert_error(await client.post(other, headers=bearer(world.a.token)), 404, "not_found")
    unknown = f"{invites_url(world)}/inv_nope/resend"
    assert_error(await client.post(unknown, headers=bearer(world.a.token)), 404, "not_found")
    assert await world.raw["email_jobs"].count_documents({}) == 1  # none of that queued anything


# --- a new link, on demand --------------------------------------------------------------------------


async def test_a_new_link_replaces_the_old_one_and_sends_nothing(
    client: httpx.AsyncClient, world: World, services: Services, email: RecordingEmail
) -> None:
    first = await invite(client, world)
    assert await mail_worker(services).run_once()
    renew = f"{invites_url(world)}/{first['id']}/link"

    made = await client.post(renew, headers=bearer(world.a.token))
    assert made.status_code == 201, made.text
    new = made.json()
    # A new invite for the same address, role and expiry; what became of the email still shows.
    assert new["id"] != first["id"] and new["token"] != first["token"]
    assert (new["email"], new["role"], new["expiresAt"], new["emailStatus"]) == (
        PAT,
        "member",
        first["expiresAt"],
        "sent",
    )
    assert new["url"].endswith(new["token"])
    # The earlier link, the emailed one, stops working; the list shows the new invite in its place.
    assert_error(await client.get(f"/api/v1/invites/{first['token']}"), 404, "not_found")
    assert (await client.get(f"/api/v1/invites/{new['token']}")).status_code == 200
    rows = await listed(client, world)
    assert new["id"] in rows and first["id"] not in rows
    # No email and so no send limit: another one at once is fine.
    again = await client.post(
        f"{invites_url(world)}/{new['id']}/link", headers=bearer(world.a.token)
    )
    assert again.status_code == 201, again.text
    assert_error(await client.get(f"/api/v1/invites/{new['token']}"), 404, "not_found")
    assert len(email.sent) == 1 and await world.raw["email_jobs"].count_documents({}) == 1
    events = await world.raw["audit_events"].find({"action": "invite.link_renewed"}).to_list(None)
    assert len(events) == 2
    assert events[0]["target"] == {"invite_id": new["id"]}
    assert events[0]["meta"] == {"email": PAT, "replaces": first["id"]}
    assert events[0]["actor"]["id"] == world.a.user_id
    assert new["token"] not in str(events) and again.json()["token"] not in str(events)


async def test_a_new_link_before_the_email_goes_out_drops_the_email(
    client: httpx.AsyncClient, world: World, services: Services, email: RecordingEmail
) -> None:
    first = await invite(client, world)
    made = await client.post(
        f"{invites_url(world)}/{first['id']}/link", headers=bearer(world.a.token)
    )
    assert made.status_code == 201, made.text
    assert made.json()["emailStatus"] is None  # "link only": the admin sends it

    assert await mail_worker(services).run_once()
    assert email.sent == []  # it would have carried the dead link
    assert (await job_of(world, first["id"]))["status"] == "cancelled"


async def test_only_a_signed_in_admin_may_make_a_new_link(services: Services, world: World) -> None:
    async with api_client(make_app(services, dashboard.router, tokens.router)) as client:
        created = await invite(client, world)
        renew = f"{invites_url(world)}/{created['id']}/link"
        member = await add_member(world.raw, world.a, "member")
        admin = await add_member(world.raw, world.a, "admin")
        made = await client.post(
            f"/api/v1/orgs/{world.a.org_id}/tokens",
            json={"name": "CI", "scopes": ["members:read", "members:write"]},
            headers=bearer(world.a.token),
        )
        assert made.status_code == 201, made.text

        assert_error(await client.post(renew, headers=bearer(member.token)), 403, "forbidden")
        assert_error(await client.post(renew), 401, "unauthenticated")
        # An API token never gets a link, whatever its scopes.
        api_token = bearer(made.json()["token"])
        assert_error(await client.post(renew, headers=api_token), 403, "session_required")
        theirs = await world.raw["invites"].find_one({"org_id": world.b.org_id})
        other = f"{invites_url(world)}/{theirs['_id']}/link"
        assert_error(await client.post(other, headers=bearer(world.a.token)), 404, "not_found")
        unknown = f"{invites_url(world)}/inv_nope/link"
        assert_error(await client.post(unknown, headers=bearer(world.a.token)), 404, "not_found")
        # Only an owner may hand out an owner's invite, as only an owner may make one.
        owners = await client.post(
            invites_url(world),
            json={"email": "boss@example.com", "role": "owner"},
            headers=bearer(world.a.token),
        )
        assert owners.status_code == 201, owners.text
        boss = f"{invites_url(world)}/{owners.json()['id']}/link"
        assert_error(await client.post(boss, headers=bearer(admin.token)), 403, "owner_required")
        # A revoked invite has no link to renew.
        revoked = await client.delete(
            f"{invites_url(world)}/{created['id']}", headers=bearer(world.a.token)
        )
        assert revoked.status_code == 204
        assert_error(await client.post(renew, headers=bearer(world.a.token)), 404, "not_found")
    assert await world.raw["audit_events"].count_documents({"action": "invite.link_renewed"}) == 0


async def test_a_retried_resend_with_the_same_key_sends_nothing_more(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    first = await invite(client, world)
    clock.advance(seconds=61)
    resend = f"{invites_url(world)}/{first['id']}/resend"
    headers = {**bearer(world.a.token), "Idempotency-Key": "retry-1"}

    once = await client.post(resend, headers=headers)
    again = await client.post(resend, headers=headers)  # the same call, retried after a timeout

    assert once.status_code == again.status_code == 201
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json()["id"] == once.json()["id"]
    # A replay never repeats a secret, and queues no second email: only the invite's job and one resend's.
    assert "token" not in again.json() and "url" not in again.json()
    assert await world.raw["email_jobs"].count_documents({"to": PAT}) == 2


async def test_one_address_is_emailed_five_times_an_hour_at_most(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    for _ in range(mail_jobs.PER_ADDRESS_HOUR):
        await invite(client, world)
        clock.advance(seconds=61)

    blocked = await client.post(
        invites_url(world), json={"email": PAT, "role": "member"}, headers=bearer(world.a.token)
    )
    assert_error(blocked, 429, "rate_limited")
    assert int(blocked.headers["retry-after"]) > 3000  # until the oldest of the five is an hour old
    await invite(client, world, "someone.else@example.com")  # the limit is per address

    clock.advance(hours=1)
    await invite(client, world)


async def test_an_org_is_limited_in_how_much_mail_it_can_trigger_in_an_hour(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    now = clock.now()
    await world.raw["email_jobs"].insert_many(
        [
            {
                "_id": f"eml_seed{i}",
                "org_id": world.a.org_id,
                "kind": "invite",
                "key": f"invite:inv_seed{i}",
                "invite_id": f"inv_seed{i}",
                "to": f"seed{i}@example.com",
                "status": "succeeded",
                "attempts": 1,
                "max_attempts": 6,
                "next_attempt_at": now,
                "created_at": now,
            }
            for i in range(mail_jobs.PER_ORG_HOUR)
        ]
    )

    blocked = await client.post(
        invites_url(world), json={"email": PAT, "role": "member"}, headers=bearer(world.a.token)
    )
    assert_error(blocked, 429, "rate_limited")
    # Another organisation's mail does not count against this one's.
    other = await client.post(
        f"/api/v1/orgs/{world.b.org_id}/invites",
        json={"email": PAT, "role": "member"},
        headers=bearer(world.b.token),
    )
    assert other.status_code == 201

    clock.advance(hours=1, seconds=1)
    await invite(client, world)


# --- what the Members page shows --------------------------------------------------------------------


async def test_an_accepted_invite_stays_listed_for_a_week(
    client: httpx.AsyncClient, world: World, clock: ManualClock
) -> None:
    created = await invite(client, world)
    signed_in = await client.post("/api/v1/auth/dev", json={"email": PAT, "name": "Pat"})
    accepted = await client.post(
        f"/api/v1/invites/{created['token']}/accept", headers=bearer(signed_in.json()["token"])
    )
    assert accepted.status_code == 200, accepted.text

    assert (await listed(client, world))[created["id"]]["status"] == "accepted"
    clock.advance(days=8)  # the owner's login has lapsed by then too, so sign in again
    again = await client.post("/api/v1/auth/dev", json={"email": world.a.email})
    assert created["id"] not in await listed(client, world, again.json()["token"])


async def test_purging_an_org_removes_its_email_jobs(
    client: httpx.AsyncClient, world: World, services: Services
) -> None:
    await invite(client, world)
    org = services.mongo.org(world.a.org)
    assert (await org.count_all())["email_jobs"] == 1

    assert await org.mark_deleting()
    await org.purge_all()
    assert await world.raw["email_jobs"].count_documents({"org_id": world.a.org_id}) == 0


# --- the message ------------------------------------------------------------------------------------


def test_the_message_escapes_what_people_typed_and_has_nothing_to_track_with() -> None:
    mail = invite_email(
        to=PAT,
        inviter="<b>Eve</b>\r\nBcc: spy@example.com",
        org='Acme <img src=x onerror=alert(1)> & "Co"',
        role="admin",
        url="https://app.example.com/invite/ivt_abc?x=1&y=2",
        expires_at=datetime(2040, 1, 22, 12, 0, tzinfo=UTC),
    )

    # One line: a name cannot add a header. (The subject is plain text, so it is not HTML-escaped.)
    assert mail.subject == (
        '<b>Eve</b> Bcc: spy@example.com invited you to join Acme <img src=x onerror=alert(1)> & "Co"'
        " on Showbug"
    )
    assert "<img" not in mail.html and "<b>" not in mail.html and "<script" not in mail.html
    assert "&lt;img src=x onerror=alert(1)&gt; &amp; &quot;Co&quot;" in mail.html
    assert "&lt;b&gt;Eve&lt;/b&gt;" in mail.html
    assert mail.html.count('href="https://app.example.com/invite/ivt_abc?x=1&amp;y=2"') == 2
    assert "x=1&y=2" not in mail.html  # an attribute never carries a bare ampersand
    assert "Accept invitation" in mail.html and "ignore this email" in mail.html
    assert "22 January 2040" in mail.text and "ignore this email" in mail.text
    assert "https://app.example.com/invite/ivt_abc?x=1&y=2" in mail.text


async def test_a_hostile_organisation_name_cannot_inject_markup_into_the_sent_email(
    client: httpx.AsyncClient, world: World, services: Services, email: RecordingEmail
) -> None:
    renamed = await client.patch(
        f"/api/v1/orgs/{world.a.org_id}",
        json={"name": "<img src=x onerror=alert(1)>"},
        headers=bearer(world.a.token),
    )
    assert renamed.status_code == 200, renamed.text
    await invite(client, world)

    assert await mail_worker(services).run_once()
    [sent] = email.sent
    assert "<img" not in sent.html and "&lt;img src=x onerror=alert(1)&gt;" in sent.html


# --- the providers ----------------------------------------------------------------------------------


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """`Settings.from_env` reads the environment and apps/api/.env: take both away from the test."""
    monkeypatch.setattr("app.config.load_dotenv", lambda *_a, **_k: None)
    for name in ("APP_ENV", "EMAIL_PROVIDER", "EMAIL_FROM", "EMAIL_REPLY_TO", "SES_REGION"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_the_provider_defaults_by_environment_and_can_be_set(
    clean_env: pytest.MonkeyPatch,
) -> None:
    from app.config import Settings

    dev = Settings.from_env()
    assert dev.email_provider == "log" and isinstance(build_sender(dev), LogSender)

    clean_env.setenv("APP_ENV", "production")
    live = Settings.from_env()
    assert live.email_provider == "ses" and isinstance(build_sender(live), SesSender)
    assert (live.email_from, live.email_reply_to, live.ses_region) == (
        "Showbug <noreply@showbugai.com>",
        None,
        "ap-south-1",
    )

    clean_env.setenv("EMAIL_PROVIDER", " LOG ")
    clean_env.setenv("EMAIL_FROM", "Acme <hi@acme.test>")
    clean_env.setenv("EMAIL_REPLY_TO", "help@acme.test")
    clean_env.setenv("SES_REGION", "eu-west-1")
    chosen = Settings.from_env()
    assert chosen.email_provider == "log"
    assert (chosen.email_from, chosen.email_reply_to, chosen.ses_region) == (
        "Acme <hi@acme.test>",
        "help@acme.test",
        "eu-west-1",
    )


def test_a_provider_that_is_not_ses_or_log_is_a_startup_problem(tmp_path: Path) -> None:
    assert settings_problems(make_settings(tmp_path)) == []
    problems = settings_problems(make_settings(tmp_path, email_provider="smtp"))
    assert problems == ["EMAIL_PROVIDER must be 'ses' or 'log'"]


async def test_services_get_the_provider_the_settings_name(
    db: Mongo, tmp_path: Path, clock: ManualClock
) -> None:
    async with services_for(db, tmp_path, clock=clock) as built:
        assert isinstance(built.email, LogSender)
    async with services_for(db, tmp_path, clock=clock, email_provider="ses") as built:
        assert isinstance(built.email, SesSender)
    fake = RecordingEmail()  # one passed in is used as given
    async with services_for(db, tmp_path, clock=clock, email=fake) as built:
        assert built.email is fake


async def test_the_log_sender_logs_in_development_and_refuses_in_production(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mail = Email(PAT, "Subject line", "the text body", "<p>html</p>")
    with caplog.at_level(logging.WARNING, logger="showbug.mail"):
        message_id = await LogSender().send(mail)
    assert message_id.startswith("log-")
    assert PAT in caplog.text and "Subject line" in caplog.text and "the text body" in caplog.text

    caplog.clear()
    with pytest.raises(EmailError) as refused:  # mail must not be dropped, or its link logged
        await LogSender(enabled=False).send(mail)
    assert refused.value.retryable is False and "EMAIL_PROVIDER=ses" in refused.value.reason
    assert caplog.text == ""


@pytest_asyncio.fixture
async def ses_client() -> Any:
    # boto3 reads its service models from disk, so the client is made off the event loop.
    return await asyncio.to_thread(
        boto3.client,
        "sesv2",
        region_name="ap-south-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


async def test_ses_gets_exactly_the_request_sesv2_expects_and_its_answer_is_returned(
    ses_client: Any,
) -> None:
    stub = Stubber(ses_client)
    text = {"Charset": "UTF-8"}
    stub.add_response(
        "send_email",
        {"MessageId": "ses-123"},
        expected_params={
            "FromEmailAddress": "Showbug <noreply@showbugai.com>",
            "Destination": {"ToAddresses": [PAT]},
            "Content": {
                "Simple": {
                    "Subject": {"Data": "Hi", **text},
                    "Body": {
                        "Text": {"Data": "plain", **text},
                        "Html": {"Data": "<p>x</p>", **text},
                    },
                }
            },
            "ReplyToAddresses": ["help@showbugai.com"],
        },
    )
    stub.add_response("send_email", {"MessageId": "ses-124"})  # no reply-to configured
    stub.activate()
    mail = Email(PAT, "Hi", "plain", "<p>x</p>")

    with_reply = SesSender(
        "Showbug <noreply@showbugai.com>",
        region="ap-south-1",
        reply_to="help@showbugai.com",
        client=ses_client,
    )
    assert await with_reply.send(mail) == "ses-123"
    without = SesSender("Showbug <noreply@showbugai.com>", region="ap-south-1", client=ses_client)
    assert await without.send(mail) == "ses-124"
    stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    ("code", "status", "retryable"),
    [
        ("ThrottlingException", 400, True),
        ("TooManyRequestsException", 429, True),
        ("InternalFailure", 500, True),
        ("SomethingNewButServerSide", 503, True),
        ("MessageRejected", 400, False),
        ("MailFromDomainNotVerifiedException", 400, False),
        ("AccessDeniedException", 403, False),
        ("NotFoundException", 404, False),
    ],
)
async def test_ses_errors_say_whether_trying_again_can_help(
    ses_client: Any, code: str, status: int, retryable: bool
) -> None:
    stub = Stubber(ses_client)
    stub.add_client_error("send_email", service_error_code=code, http_status_code=status)
    stub.activate()
    sender = SesSender("Showbug <noreply@showbugai.com>", region="ap-south-1", client=ses_client)

    with pytest.raises(EmailError) as failed:
        await sender.send(Email(PAT, "Hi", "plain", "<p>x</p>"))
    assert failed.value.retryable is retryable
    assert failed.value.reason == f"SES {code}"  # the code only: the message can name accounts


async def test_a_network_failure_is_retryable_and_says_nothing_about_the_endpoint() -> None:
    class Unreachable:
        def send_email(self, **_kwargs: Any) -> Any:
            raise EndpointConnectionError(endpoint_url="https://email.secret-host.example")

    sender = SesSender("a@b.co", region="ap-south-1", client=Unreachable())
    with pytest.raises(EmailError) as failed:
        await sender.send(Email(PAT, "Hi", "plain", "<p>x</p>"))
    assert failed.value.retryable is True
    assert "secret-host" not in failed.value.reason
