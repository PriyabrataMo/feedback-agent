import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

API_ROOT = Path(__file__).resolve().parent.parent  # apps/api
# The range an organisation may keep its recordings for (docs/tenancy.md, "Retention").
MIN_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 365


@dataclass(frozen=True)
class S3Config:
    """
    Managed-mode S3 settings (our bucket). Credentials are NOT config: boto3's default chain
    (env vars, shared profile, instance/task role) supplies them. BYOB role ARN + ExternalId are
    per project, not global (see storage.s3.ByobConfig).
    """

    bucket: str | None = None
    region: str | None = None
    # Set for S3-compatible stores (MinIO, R2, localstack). Switches to path-style addressing.
    endpoint_url: str | None = None
    # Optional prefix inside the managed bucket (keys already carry the tenant prefix).
    key_prefix: str = ""


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: API_ROOT / ".data")
    environment: str = "development"
    # Secrets are repr=False so a logged Settings (or a traceback that shows one) never prints them.
    # HMAC secret for the dev-only signed storage URLs.
    dev_storage_secret: str = field(default="dev-only-secret", repr=False)
    openai_api_key: str | None = field(default=None, repr=False)
    realtime_model: str = "gpt-realtime"
    realtime_voice: str = "marin"
    # "local" (dev disk) or "s3" (managed bucket; BYOB projects always use S3).
    storage_backend: str = "local"
    s3: S3Config = field(default_factory=S3Config)
    # MongoDB holds every tenant's data (docs/tenancy.md). Atlas URIs carry credentials: never log one.
    mongodb_uri: str | None = field(default=None, repr=False)
    mongodb_db: str = "showbug_dev"
    # Fernet key that encrypts per-project secrets at rest. `secrets_key_previous` only decrypts, so
    # rows written before a rotation stay readable until they are re-encrypted.
    secrets_key: str | None = field(default=None, repr=False)
    secrets_key_previous: str | None = field(default=None, repr=False)
    # Google OAuth client id: the audience every Google ID token must carry (docs/google-oauth.md).
    # Not a secret; the client secret lives only on the Next.js server.
    google_client_id: str | None = None
    # Where the dashboard is served. Invite links are built from it, and so is the loader URL of the install snippet.
    dashboard_base_url: str = "http://localhost:3000"
    # The API origin as browsers and agents reach it, for the install snippet's `data-api`. Unset: the origin the
    # request itself arrived on (behind the proxy that is the public host).
    public_api_url: str | None = None
    # Single-account demo sign-in (POST /auth/demo). Off unless both are set. The hash is the
    # `scrypt$...` form app/tenancy/passwords.py writes.
    demo_login_email: str | None = None
    demo_login_password_hash: str | None = field(default=None, repr=False)
    # Outbound email (docs/deploy.md, "Email"). "ses" sends through AWS SES with the machine's own
    # credentials; "log" only writes the message to the log, for development. The sender must be an
    # address on a verified SES identity.
    email_provider: str = "log"
    email_from: str = "Showbug <noreply@showbugai.com>"
    email_reply_to: str | None = None
    ses_region: str = "ap-south-1"

    # Integrations (docs/integrations.md). Each provider is offered only when its keys are set.
    linear_client_id: str | None = None
    linear_client_secret: str | None = field(default=None, repr=False)
    github_app_id: str | None = None
    github_app_slug: str | None = None
    github_app_private_key: str | None = field(default=None, repr=False)
    github_app_client_id: str | None = None
    github_app_client_secret: str | None = field(default=None, repr=False)
    github_app_webhook_secret: str | None = field(default=None, repr=False)
    # Development and tests only: where to reach a provider's host instead (a fake in the e2e run), as a JSON object
    # of host to URL, e.g. {"api.linear.app": "http://127.0.0.1:8116"}. Never read in production.
    provider_urls: dict[str, str] = field(default_factory=dict)
    # Connections kept open to MongoDB. A new one costs several round trips (TLS and sign-in), which is
    # about a second to a distant Atlas cluster, so a burst of requests must not wait for them.
    mongodb_min_pool: int = 10
    # Concurrent jobs per worker process, and whether the API process runs one (development only).
    worker_concurrency: int = 8
    delivery_worker_in_api: bool = True
    # Requests per minute one API token may make (app/ratelimit.py).
    api_token_rate_per_minute: int = 120
    # How many sessions may start in any 24 hours (docs/tenancy.md, "Quotas and abuse limits"): one
    # organisation's share, and the whole platform's, which is the spend ceiling for realtime AI. A session
    # is capped at its project's length (600 s at most), so the worst case is this many sessions of that
    # length. Each environment counts its own database. 0 stops new sessions.
    org_daily_sessions: int = 200
    platform_daily_sessions: int = 500
    # Days a recorded session is kept before the worker deletes it, for an organisation that has not chosen its
    # own. The storage bucket's lifecycle rule (infra/aws/storage.cfn.yaml, RetentionDays) is the backstop and
    # must be longer than the longest retention an organisation may pick, or it deletes recordings first.
    retention_days: int = 90
    # Whether finalising a recording deletes the chunks and segments it was made from. Off, the originals stay until
    # retention removes the session, so the previous build (which reads them) still plays every recording after a
    # rollback: the expand half of expand and contract. Turn it on once that build can no longer be rolled back to.
    finalize_drops_sources: bool = False
    # The kill switch for the worker's lifecycle jobs (app/tenancy/lifecycle.py): `LIFECYCLE=off` stops it asking for
    # them, and a retention or purge job that was already queued refuses to run and is tried again later. They
    # delete data, so they can be stopped without a deploy. Finalising a recording is not one of them.
    lifecycle: bool = True
    # Answer a dashboard's request for a finished recording with a short-lived link to the bucket instead of
    # streaming it through this process. Needs the bucket's CORS rule for GET (storage.cfn.yaml, PlaybackOrigins).
    playback_direct: bool = False

    # The landing page's waitlist (docs/deploy.md, "Waitlist"): POST /api/v1/waitlist, in a database of its
    # own, never next to tenant data. Until the database and the salt are both set the route answers 503;
    # development falls back to local values, a deployment must say them.
    waitlist_db: str | None = None
    # Salt of the hash that stands in for a visitor's IP address. Keep it stable: it keys the rate limit.
    waitlist_ip_salt: str | None = field(default=None, repr=False)
    # Pages whose browsers may call the route, as written (app/routes/waitlist.py puts them in normal form).
    waitlist_allowed_origins: tuple[str, ...] = ()

    @property
    def demo_login_enabled(self) -> bool:
        return bool(self.demo_login_email and self.demo_login_password_hash)

    @property
    def is_production(self) -> bool:
        """True for anything but an explicit development/test env, so a typo like "prod" fails closed."""
        return _is_production(self.environment)

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(API_ROOT / ".env")
        environment = os.environ.get("APP_ENV", "development")
        prod = _is_production(environment)
        return cls(
            data_dir=Path(os.environ.get("DATA_DIR", API_ROOT / ".data")),
            environment=environment,
            dev_storage_secret=os.environ.get("DEV_STORAGE_SECRET", "dev-only-secret"),
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            realtime_model=os.environ.get("REALTIME_MODEL", "gpt-realtime"),
            realtime_voice=os.environ.get("REALTIME_VOICE", "marin"),
            storage_backend=(os.environ.get("STORAGE_BACKEND") or "local").strip().lower(),
            s3=S3Config(
                bucket=os.environ.get("S3_BUCKET") or None,
                region=os.environ.get("S3_REGION") or None,
                endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
                key_prefix=(os.environ.get("S3_KEY_PREFIX") or "").strip("/"),
            ),
            mongodb_uri=os.environ.get("MONGODB_URI") or None,
            # Both environments get a database of their own: the waitlist already lives in
            # "showbug", and tenant collections must never be created next to a public form's data.
            mongodb_db=os.environ.get("MONGODB_DB")
            or ("showbug_app" if _is_production(environment) else "showbug_dev"),
            secrets_key=os.environ.get("SECRETS_KEY") or None,
            secrets_key_previous=os.environ.get("SECRETS_KEY_PREVIOUS") or None,
            google_client_id=(os.environ.get("GOOGLE_CLIENT_ID") or "").strip() or None,
            dashboard_base_url=(
                os.environ.get("DASHBOARD_BASE_URL") or "http://localhost:3000"
            ).rstrip("/"),
            public_api_url=(_opt("PUBLIC_API_URL") or "").rstrip("/") or None,
            demo_login_email=(os.environ.get("DEMO_LOGIN_EMAIL") or "").strip() or None,
            demo_login_password_hash=(os.environ.get("DEMO_LOGIN_PASSWORD_HASH") or "").strip()
            or None,
            # A production-grade deployment sends for real unless told otherwise.
            email_provider=(
                _opt("EMAIL_PROVIDER") or ("ses" if _is_production(environment) else "log")
            ).lower(),
            email_from=_opt("EMAIL_FROM") or cls.email_from,
            email_reply_to=_opt("EMAIL_REPLY_TO"),
            ses_region=_opt("SES_REGION") or cls.ses_region,
            linear_client_id=_opt("LINEAR_OAUTH_CLIENT_ID"),
            linear_client_secret=_opt("LINEAR_OAUTH_CLIENT_SECRET"),
            github_app_id=_opt("GITHUB_APP_ID"),
            github_app_slug=_opt("GITHUB_APP_SLUG"),
            # Secrets Manager values are single-line: a PEM may arrive with literal "\\n".
            github_app_private_key=(_opt("GITHUB_APP_PRIVATE_KEY") or "").replace("\\n", "\n")
            or None,
            github_app_client_id=_opt("GITHUB_APP_CLIENT_ID"),
            github_app_client_secret=_opt("GITHUB_APP_CLIENT_SECRET"),
            github_app_webhook_secret=_opt("GITHUB_APP_WEBHOOK_SECRET"),
            provider_urls={} if prod else _hosts("PROVIDER_URLS"),
            mongodb_min_pool=max(0, int(os.environ.get("MONGODB_MIN_POOL") or 10)),
            worker_concurrency=max(1, int(os.environ.get("WORKER_CONCURRENCY") or 8)),
            api_token_rate_per_minute=max(
                1, int(os.environ.get("API_TOKEN_RATE_PER_MINUTE") or 120)
            ),
            org_daily_sessions=max(0, int(os.environ.get("ORG_DAILY_SESSIONS") or 200)),
            platform_daily_sessions=max(0, int(os.environ.get("PLATFORM_DAILY_SESSIONS") or 500)),
            retention_days=min(
                max(int(os.environ.get("RETENTION_DAYS") or 90), MIN_RETENTION_DAYS),
                MAX_RETENTION_DAYS,
            ),
            finalize_drops_sources=(os.environ.get("FINALIZE_DROP_SOURCES") or "").strip().lower()
            in ("1", "on", "true", "yes"),
            lifecycle=(os.environ.get("LIFECYCLE") or "").strip().lower()
            not in ("off", "0", "false", "no"),
            playback_direct=(os.environ.get("PLAYBACK_DIRECT") or "").strip().lower()
            in ("1", "on", "true", "yes"),
            waitlist_db=_opt("WAITLIST_DB") or (None if prod else "showbug_waitlist_dev"),
            waitlist_ip_salt=_opt("WAITLIST_IP_SALT") or (None if prod else "dev-only-salt"),
            waitlist_allowed_origins=_csv("WAITLIST_ALLOWED_ORIGINS")
            or (() if prod else _LOCAL_WEB_ORIGINS),
            delivery_worker_in_api=(os.environ.get("DELIVERY_WORKER") or "").strip().lower()
            != "off"
            and not _is_production(environment),
        )


def _opt(name: str) -> str | None:
    return (os.environ.get(name) or "").strip() or None


def _hosts(name: str) -> dict[str, str]:
    try:
        found = json.loads(os.environ.get(name) or "{}")
    except ValueError:
        return {}
    return (
        {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(found, dict)
        else {}
    )


def _csv(name: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in (os.environ.get(name) or "").split(",") if part.strip())


# Where the web app runs on a developer's machine: the waitlist form may call a local API from there.
_LOCAL_WEB_ORIGINS = ("http://localhost:3000", "http://localhost:3001")


def _is_production(environment: str) -> bool:
    return environment.strip().lower() not in ("development", "test")
