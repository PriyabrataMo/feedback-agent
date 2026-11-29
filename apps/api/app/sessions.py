import builtins
import json
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

SessionStatus = Literal["active", "ended", "abandoned"]
# pending: queued; creating: claimed by a worker; created/failed: terminal; skipped: project has no sink.
TicketStatus = Literal["pending", "creating", "created", "failed", "skipped"]
# Where a report is in the team's workflow, who has it and how urgent it is (app/tenancy/triage.py). A row from
# before triage existed has none of these and reads as `new`, unassigned, with no priority. The migration that
# validates them (0010) keeps its own copy of the lists: it must never change once applied.
TriageState = Literal["new", "triaged", "in_progress", "resolved", "ignored"]
Priority = Literal["urgent", "high", "medium", "low"]
TRIAGE_STATES: tuple[TriageState, ...] = ("new", "triaged", "in_progress", "resolved", "ignored")
PRIORITIES: tuple[Priority, ...] = ("urgent", "high", "medium", "low")
# What the summary wrote that a list or a page shows, read out of `ticket_draft` (app/integrations/summary.py).
DRAFT_FIELDS = (
    "title",
    "severity",
    "area",
    "frequency",
    "confidence",
    "expected",
    "actual",
    "missing_info",
)


class Session(BaseModel):
    """Serialised with camelCase aliases: this shape is the SDK/dashboard contract."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: str
    project_id: str
    status: SessionStatus
    url: str
    user_agent: str
    end_user: dict | None
    realtime_provider: str
    started_at: str
    ended_at: str | None
    # Object-storage prefix; everything for this session lives under it.
    prefix: str
    transcript: list[dict]
    context: dict | None
    # Summed provider token usage by modality, reported by the SDK at session end.
    usage: dict | None
    # Ticket pipeline state (app/worker). All None until the session ends.
    ticket_status: TicketStatus | None = None
    ticket_url: str | None = None
    ticket_external_id: str | None = None
    # Short, secret-free reason for the last failure; shown on the dashboard.
    ticket_error: str | None = None
    # Why a session that ended got no ticket although it could have: "empty" (nothing was reported). None otherwise.
    ticket_skip_reason: str | None = None
    summary: str | None = None
    repro_steps: list[str] | None = None
    # The report the summary wrote. None until it exists (see `summary_status`).
    title: str | None = None
    severity: str | None = None
    area: str | None = None
    frequency: str | None = None
    confidence: str | None = None
    expected: str | None = None
    actual: str | None = None
    missing_info: list[str] | None = None
    # Where it was reported from (app/insights/facets.py).
    env: dict | None = None
    # ready: drafted. pending: ended and waiting for it. None: still recording, or abandoned.
    summary_status: Literal["ready", "pending"] | None = None
    triage: TriageState = "new"
    # A member of the organisation, or None.
    assignee_id: str | None = None
    priority: Priority | None = None
    # The full rendered draft, kept so a retry never re-bills the LLM. Internal: not in the API shape.
    ticket_draft: dict | None = Field(default=None, exclude=True)
    # What the worker made of the recording when the session ended (app/tenancy/finalize.py): its one media
    # object and its one events object. None until then, and for a session from before it existed. Internal.
    final: dict | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _from_draft(self) -> Self:
        draft = self.ticket_draft or {}
        for name in DRAFT_FIELDS:
            if (value := draft.get(name)) is not None:
                setattr(self, name, value)
        if self.status == "ended":
            self.summary_status = "ready" if draft else "pending"
        return self

    def to_api(self) -> dict:
        return self.model_dump(by_alias=True)


# What a page captured that says something went wrong or what the reporter did (not the plain console and
# network logs, which almost every page fills by itself).
_PAGE_SIGNALS = ("consoleErrors", "failedRequests", "clicks", "navigations")


def is_empty_report(transcript: list[dict] | None, context: dict | None) -> bool:
    """
    A session that reported nothing: the reporter said nothing (the agent talking alone is not a report) and
    the page captured no error, failed request, click or navigation. Deliberately narrow: anything else,
    including a session that only has a recording, still makes a ticket.
    """
    for line in transcript or ():
        if (
            isinstance(line, dict)
            and line.get("role") == "user"
            and str(line.get("text") or "").strip()
        ):
            return False
    return not any(isinstance(context, dict) and context.get(key) for key in _PAGE_SIGNALS)


def new_session_id() -> str:
    return f"ses_{secrets.token_hex(8)}"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    status TEXT NOT NULL,
    url TEXT NOT NULL,
    user_agent TEXT NOT NULL,
    end_user TEXT,
    realtime_provider TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    prefix TEXT NOT NULL,
    transcript TEXT NOT NULL,
    context TEXT,
    usage TEXT
);
CREATE INDEX IF NOT EXISTS sessions_project_started ON sessions (project_id, started_at);
"""


# Columns added after the first release. Existing .data/sessions.db files get them via ALTER TABLE.
_TICKET_COLUMNS = {
    "ticket_status": "TEXT",
    "ticket_url": "TEXT",
    "ticket_external_id": "TEXT",
    "ticket_error": "TEXT",
    "summary": "TEXT",
    "repro_steps": "TEXT",
    "ticket_draft": "TEXT",
}
_TICKET_JSON = {"repro_steps", "ticket_draft"}
# Per-session counters behind the upload caps (app/tenancy/limits.py).
_COUNTERS = ("event_segments", "media_urls", "media_bytes", "event_bytes")


def _migrate(db: sqlite3.Connection) -> None:
    have = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
    for name, sql_type in _TICKET_COLUMNS.items():  # names are constants above, never user input
        if name not in have:
            db.execute(f"ALTER TABLE sessions ADD COLUMN {name} {sql_type}")
    for name in _COUNTERS:
        if name not in have:
            db.execute(f"ALTER TABLE sessions ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")


def _loads(value: str | None):
    return None if value is None else json.loads(value)


def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        project_id=row["project_id"],
        status=row["status"],
        url=row["url"],
        user_agent=row["user_agent"],
        end_user=_loads(row["end_user"]),
        realtime_provider=row["realtime_provider"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        prefix=row["prefix"],
        transcript=json.loads(row["transcript"]),
        context=_loads(row["context"]),
        usage=_loads(row["usage"]),
        ticket_status=row["ticket_status"],
        ticket_url=row["ticket_url"],
        ticket_external_id=row["ticket_external_id"],
        ticket_error=row["ticket_error"],
        summary=row["summary"],
        repro_steps=_loads(row["repro_steps"]),
        ticket_draft=_loads(row["ticket_draft"]),
    )


class SessionStore:
    """
    Dev store on stdlib sqlite3 (one file). Calls are sync and microsecond-scale, so they run inline
    on the event loop; the Postgres version (asyncpg/SQLAlchemy) makes them awaitable.
    """

    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)
            with self._db:
                _migrate(self._db)

    def create(
        self,
        *,
        id: str,
        project_id: str,
        url: str,
        user_agent: str,
        end_user: dict | None,
        realtime_provider: str,
        prefix: str,
    ) -> Session:
        session = Session(
            id=id,
            project_id=project_id,
            status="active",
            url=url,
            user_agent=user_agent,
            end_user=end_user,
            realtime_provider=realtime_provider,
            started_at=_now(),
            ended_at=None,
            prefix=prefix,
            transcript=[],
            context=None,
            usage=None,
        )
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO sessions (id, project_id, status, url, user_agent, end_user, realtime_provider,"
                " started_at, ended_at, prefix, transcript, context, usage) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session.id,
                    session.project_id,
                    session.status,
                    session.url,
                    session.user_agent,
                    json.dumps(session.end_user) if session.end_user is not None else None,
                    session.realtime_provider,
                    session.started_at,
                    None,
                    session.prefix,
                    "[]",
                    None,
                    None,
                ),
            )
        return session

    def delete(self, id: str) -> None:
        """Releases a reserved slot whose provider call failed."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM sessions WHERE id = ?", (id,))

    def get(self, id: str) -> Session | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM sessions WHERE id = ?", (id,)).fetchone()
        return _row_to_session(row) if row else None

    def list_for_projects(
        self, project_ids: builtins.list[str], *, limit: int = 200
    ) -> builtins.list[Session]:
        """The newest sessions of these projects only: how an organisation sees its own and no others."""
        if not project_ids:
            return []
        marks = ",".join(
            "?" * len(project_ids)
        )  # placeholders only; the ids are bound, not spliced
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM sessions WHERE project_id IN ({marks}) ORDER BY started_at DESC LIMIT ?",
                (*project_ids, limit),
            ).fetchall()
        return [_row_to_session(r) for r in rows]

    def recent_count(self, project_id: str, since: timedelta) -> int:
        cutoff = (
            (datetime.now(UTC) - since).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) FROM sessions WHERE project_id = ? AND started_at >= ?",
                (project_id, cutoff),
            ).fetchone()
        return row[0]

    def end(
        self,
        id: str,
        *,
        transcript: builtins.list[dict],
        context: dict | None,
        usage: dict | None,
    ) -> Session | None:
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE sessions SET status='ended', ended_at=?, transcript=?, context=?, usage=?"
                " WHERE id=? AND status='active'",
                (
                    _now(),
                    json.dumps(transcript),
                    json.dumps(context) if context is not None else None,
                    json.dumps(usage) if usage is not None else None,
                    id,
                ),
            )
        return self.get(id) if cur.rowcount else None

    def count_up(self, id: str, counter: str, limit: int, by: int = 1) -> bool:
        """Add `by` to a per-session counter. False, and nothing counted, if that would pass `limit`."""
        if counter not in _COUNTERS:
            raise ValueError(f"unknown counter {counter!r}")
        with self._lock, self._db:
            cur = self._db.execute(
                f"UPDATE sessions SET {counter}={counter}+? WHERE id=? AND {counter}<=?",
                (by, id, limit - by),
            )
        return cur.rowcount > 0

    # --- ticket pipeline -------------------------------------------------------------------------

    def mark_ticket_pending(self, id: str) -> bool:
        """Queue a session for ticketing. A no-op (False) if a ticket is already queued, running or created."""
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE sessions SET ticket_status='pending', ticket_error=NULL WHERE id=? AND status='ended'"
                " AND (ticket_status IS NULL OR ticket_status IN ('failed','skipped'))",
                (id,),
            )
        return cur.rowcount > 0

    def claim_ticket(self, id: str) -> bool:
        """Atomically move pending/failed -> creating. Exactly one caller wins, so a job never runs twice."""
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE sessions SET ticket_status='creating', ticket_error=NULL WHERE id=?"
                " AND ticket_status IN ('pending','failed')",
                (id,),
            )
        return cur.rowcount > 0

    def set_ticket(self, id: str, **fields: object) -> None:
        unknown = set(fields) - set(_TICKET_COLUMNS)
        if unknown:
            raise ValueError(f"unknown ticket fields: {sorted(unknown)}")
        if not fields:
            return
        values = [
            json.dumps(v) if k in _TICKET_JSON and v is not None else v for k, v in fields.items()
        ]
        assignments = ", ".join(
            f"{k}=?" for k in fields
        )  # keys validated against _TICKET_COLUMNS above
        with self._lock, self._db:
            self._db.execute(f"UPDATE sessions SET {assignments} WHERE id=?", (*values, id))

    def requeue_interrupted_tickets(self) -> builtins.list[str]:
        """After a restart: creating -> pending (the sink is idempotent), return ids that still need a ticket."""
        with self._lock, self._db:
            self._db.execute(
                "UPDATE sessions SET ticket_status='pending' WHERE ticket_status='creating'"
            )
            rows = self._db.execute(
                "SELECT id FROM sessions WHERE status='ended' AND ticket_status='pending' ORDER BY ended_at"
            ).fetchall()
        return [r["id"] for r in rows]
