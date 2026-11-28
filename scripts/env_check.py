#!/usr/bin/env python3
"""
Check that a Showbug environment is complete before you run it or deploy it.

Prints PASS, WARN or FAIL for each requirement and exits 1 if anything FAILed. It never prints a
value: not a key, not a connection string, not a host. Only the names of variables and fixed
sentences. No network unless you pass --connect.

Run it from apps/api so the API's own virtualenv (PyMongo, python-dotenv, cryptography) is used:

    cd apps/api && uv run python ../../scripts/env_check.py                 # development (default)
    cd apps/api && uv run python ../../scripts/env_check.py --env production \\
        --env-file ../../prod-api.env --web-env-file ../../prod-web.env

or from the repo root: `bun run check:env` and `bun run check:env -- --env production ...`.

What is read:
  API   Settings.from_env() from apps/api/app/config.py (which also loads apps/api/.env), plus the
        few variables the ticket worker reads straight from the environment.
        --no-dotenv     do not read apps/api/.env or apps/web/.env.local, only the environment
        --env-file F    read F instead of apps/api/.env (the real environment still wins, as with
                        python-dotenv). Put APP_ENV=production in it for a production check: the
                        Docker image sets it, a bare secrets file does not.
  Web   a file, never the process environment (the web app and the API share variable names with
        different meanings). apps/web/.env.local by default; --web-env-file F to choose one, for
        example one written by `vercel env pull`.

--connect pings MongoDB with the URIs that were read (a replica set must answer). Only the exception
class and error code are printed on failure, never the message, which can contain the URI.
"""

import argparse
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API_DIR = ROOT / "apps" / "api"
WEB_ENV_DEFAULT = ROOT / "apps" / "web" / ".env.local"

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

WEB_DB_DEFAULT = "showbug"  # the production waitlist's database (app/state.py WAITLIST_DATABASE)
DEV_STORAGE_DEFAULTS = (
    "dev-only-secret",
    "change-me",
)  # the code default and the .env.example placeholder
SYSTEM_DBS = ("admin", "local", "config")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal")
AWS_CREDENTIAL_SOURCES = (
    "AWS_PROFILE",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
)


# ---------------------------------------------------------------------------------------------
# Results


class Findings:
    """What one variable's check found. Nothing recorded means it passed."""

    def __init__(self) -> None:
        self.fails: list[str] = []
        self.warns: list[str] = []

    def fail(self, note: str) -> None:
        self.fails.append(note)

    def warn(self, note: str) -> None:
        self.warns.append(note)


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str]] = []

    def add(self, level: str, scope: str, name: str, note: str) -> None:
        self.rows.append((level, scope, name, note))

    def emit(self, scope: str, name: str, found: Findings, ok: str) -> None:
        if found.fails:
            self.add(FAIL, scope, name, "; ".join(found.fails + found.warns))
        elif found.warns:
            self.add(WARN, scope, name, "; ".join(found.warns))
        else:
            self.add(PASS, scope, name, ok)

    def count(self, level: str) -> int:
        return sum(1 for row in self.rows if row[0] == level)


# ---------------------------------------------------------------------------------------------
# Reading values (and only reading: nothing below prints one)


class Env:
    """A mapping where blank means unset."""

    def __init__(self, values: Mapping[str, str | None]):
        self._values = values

    def get(self, name: str) -> str | None:
        value = self._values.get(name)
        return value if value is not None and value.strip() else None

    def declared_empty(self, name: str) -> bool:
        value = self._values.get(name)
        return value is not None and not value.strip()


def setting(settings: object | None, attr: str, fallback: object) -> object:
    """A Settings field, or `fallback` if config.py no longer has it (it is being reworked)."""
    return getattr(settings, attr, fallback) if settings is not None else fallback


def padded(value: str) -> bool:
    """Surrounding whitespace or quotes: what a bad copy-paste into a dashboard leaves behind."""
    quoted = len(value) > 1 and value[0] == value[-1] and value[0] in "\"'"
    return value != value.strip() or quoted


def is_http_url(value: str, *, https_only: bool = False) -> bool:
    pattern = r"^https://[^\s/]+" if https_only else r"^https?://[^\s/]+"
    return re.match(pattern, value, re.IGNORECASE) is not None


def uri_authority(uri: str) -> str:
    rest = uri.split("://", 1)[1] if "://" in uri else uri
    return re.split(r"[/?]", rest, maxsplit=1)[0]


def uri_hosts(uri: str) -> list[str]:
    authority = uri_authority(uri).rsplit("@", 1)[-1]
    hosts = []
    for part in authority.split(","):
        part = part.strip()
        if part.startswith("["):
            host = part[1:].split("]", 1)[0]
        elif part.count(":") == 1:
            host = part.split(":", 1)[0]
        else:
            host = part
        if host:
            hosts.append(host.lower())
    return hosts


def is_local_host(host: str) -> bool:
    return host in LOCAL_HOSTS or host.startswith("127.") or host.endswith(".localhost")


def valid_fernet(key: str) -> bool | None:
    """None when the cryptography package is not importable (run this through the API's venv)."""
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    try:
        Fernet(key)
    except (ValueError, TypeError):
        return False
    return True


def mongo_uri_findings(uri: str, prod: bool, found: Findings) -> None:
    if not re.match(r"^mongodb(\+srv)?://[^\s/@]", uri):
        found.fail("must start with mongodb:// or mongodb+srv://")
        return
    if padded(uri):
        found.warn("has surrounding whitespace or quotes")
    if uri.startswith("mongodb://"):
        try:
            from pymongo.uri_parser import parse_uri

            parse_uri(uri.strip())  # offline for mongodb://; mongodb+srv:// would need DNS
        except ImportError:
            pass
        except Exception:
            found.fail("does not parse as a MongoDB connection string")
    if prod:
        if any(is_local_host(host) for host in uri_hosts(uri)):
            found.fail("points at this machine (localhost): production needs the Atlas cluster")
        if "@" not in uri_authority(uri):
            found.warn("has no username and password in it")
        if re.search(r"[?&]directConnection=true", uri, re.IGNORECASE):
            found.warn("directConnection=true turns off failover; Atlas URIs should not set it")


def db_name_findings(db: str, prod: bool, found: Findings) -> None:
    if db == WEB_DB_DEFAULT:
        found.fail(
            f'is "{WEB_DB_DEFAULT}": the waitlist owns that database. Use showbug_app (production) or showbug_dev'
        )
    elif db in SYSTEM_DBS:
        found.fail("is a MongoDB system database")
    elif not db or len(db) > 63 or re.search(r'[/\\. "$*<>:|?\x00]', db):
        found.fail("is not a valid MongoDB database name")
    elif prod and db.endswith("_dev"):
        found.warn("ends in _dev: is this the development database?")
    elif not prod and db == "showbug_app":
        found.warn("is the production database name: is development pointed at production data?")


# ---------------------------------------------------------------------------------------------
# API checks


def check_api(report: Report, prod: bool, settings: object | None, env: Env) -> None:
    scope = "api"

    # --- APP_ENV
    environment = str(setting(settings, "environment", env.get("APP_ENV") or "development"))
    prod_like = bool(
        setting(
            settings, "is_production", environment.strip().lower() not in ("development", "test")
        )
    )
    found = Findings()
    if prod and not prod_like:
        found.fail(
            "is development or test (or unset, which means development). The image and "
            "the deploy set APP_ENV: put it in the file you are checking"
        )
    elif not prod and prod_like:
        found.warn(
            "is production-like: SECRETS_KEY and a non-default DEV_STORAGE_SECRET are mandatory"
        )
    report.emit(scope, "APP_ENV", found, "production-like" if prod else "development")

    # --- MongoDB
    uri = setting(settings, "mongodb_uri", env.get("MONGODB_URI"))
    found = Findings()
    if not uri:
        note = "not set: the API cannot store anything without it"
        if not prod:
            note += " (scripts/dev.sh supplies the local replica set; set it yourself otherwise)"
        (found.fail if prod else found.warn)(note)
    else:
        mongo_uri_findings(str(uri), prod, found)
    report.emit(
        scope, "MONGODB_URI", found, "set, well formed" + (", not localhost" if prod else "")
    )

    default_db = "showbug_app" if prod_like else "showbug_dev"
    db = str(setting(settings, "mongodb_db", env.get("MONGODB_DB") or default_db))
    found = Findings()
    db_name_findings(db, prod, found)
    report.emit(scope, "MONGODB_DB", found, "not the waitlist database")

    # --- Waitlist (POST /api/v1/waitlist). Without a database and a salt the route answers 503, so
    # every sign-up on the landing page is lost.
    wl_db = setting(settings, "waitlist_db", env.get("WAITLIST_DB"))
    found = Findings()
    if not wl_db:
        if prod_like or prod:
            found.fail("not set: the waitlist route answers 503 until it is (the deploy sets it)")
        ok = "not set: development uses showbug_waitlist_dev"
    else:
        ok = "set, not the tenant database"
        if str(wl_db).strip().lower() == db.lower():
            found.fail("is the same database as MONGODB_DB: the waitlist needs one of its own")
    report.emit(scope, "WAITLIST_DB", found, ok)

    salt = setting(settings, "waitlist_ip_salt", env.get("WAITLIST_IP_SALT"))
    found = Findings()
    if not salt:
        if prod_like or prod:
            found.fail("not set: the waitlist route answers 503 until it is")
        ok = "not set: development falls back to a fixed salt"
    else:
        ok = "set"
        if padded(str(salt)):
            found.warn("has surrounding whitespace or quotes")
        if (prod_like or prod) and len(str(salt).strip()) < 16:
            found.warn(
                "is shorter than 16 characters: use a long random value (openssl rand -hex 32)"
            )
    report.emit(scope, "WAITLIST_IP_SALT", found, ok)

    origins = setting(
        settings,
        "waitlist_allowed_origins",
        tuple(
            p.strip() for p in (env.get("WAITLIST_ALLOWED_ORIGINS") or "").split(",") if p.strip()
        ),
    )
    found = Findings()
    if not origins:
        if prod_like or prod:
            found.warn(
                "not set: no web page may call the waitlist route from a browser (the deploy sets it)"
            )
    elif any(not is_http_url(str(origin)) for origin in origins):
        found.warn("has an entry that is not an http(s) origin: it matches nothing")
    report.emit(scope, "WAITLIST_ALLOWED_ORIGINS", found, "set")

    # --- Encryption keys
    key = setting(settings, "secrets_key", env.get("SECRETS_KEY"))
    found = Findings()
    if not key:
        if prod_like or prod:
            found.fail(
                "not set: required outside development. Generate one: python -m app.cli gen-key"
            )
        ok = "not set: development derives one from DEV_STORAGE_SECRET"
    else:
        ok = "set, a valid Fernet key"
        if padded(str(key)):
            found.warn("has surrounding whitespace or quotes")
        verdict = valid_fernet(str(key).strip())
        if verdict is False:
            found.fail(
                "is not a valid Fernet key (url-safe base64 of 32 bytes). Generate one: python -m app.cli gen-key"
            )
        elif verdict is None:
            found.warn(
                "could not be validated: cryptography is not importable (run through uv in apps/api)"
            )
    report.emit(scope, "SECRETS_KEY", found, ok)

    previous = setting(settings, "secrets_key_previous", env.get("SECRETS_KEY_PREVIOUS"))
    found = Findings()
    if previous:
        keys = [part.strip() for part in str(previous).split(",") if part.strip()]
        bad = sum(1 for part in keys if valid_fernet(part) is False)
        if bad:
            found.fail(f"{bad} of {len(keys)} comma-separated keys are not valid Fernet keys")
        if key and str(key).strip() in keys:
            found.warn("lists the current SECRETS_KEY: it only needs the old ones")
        found.warn("set: a rotation is in progress. Remove it once `reencrypt` has finished")
    report.emit(scope, "SECRETS_KEY_PREVIOUS", found, "not set: no key rotation in progress")

    # --- OpenAI
    openai = setting(settings, "openai_api_key", env.get("OPENAI_API_KEY"))
    found = Findings()
    if not openai:
        if prod:
            found.fail("not set: the voice agent cannot start a session")
        else:
            found.warn("not set: the agent runs as a mock")
    elif padded(str(openai)):
        found.warn("has surrounding whitespace or quotes")
    report.emit(scope, "OPENAI_API_KEY", found, "set")

    # --- Storage
    backend = str(
        setting(
            settings, "storage_backend", (env.get("STORAGE_BACKEND") or "local").strip().lower()
        )
    )
    s3 = setting(settings, "s3", None)
    bucket = getattr(s3, "bucket", None) if s3 is not None else env.get("S3_BUCKET")
    region = getattr(s3, "region", None) if s3 is not None else env.get("S3_REGION")
    found = Findings()
    if backend not in ("local", "s3"):
        found.fail("must be local or s3")
    elif backend == "local" and prod:
        found.warn(
            "local: files live on the machine's disk and a Fly redeploy loses them unless a volume is mounted at DATA_DIR"
        )
    report.emit(scope, "STORAGE_BACKEND", found, backend)

    if backend == "s3":
        found = Findings()
        if not bucket:
            found.fail("S3_BUCKET is not set")
        if not region:
            found.fail("S3_REGION is not set")
        report.emit(scope, "S3_BUCKET, S3_REGION", found, "both set")

        # The prefix has no default in the code, and the IAM policy that infra/aws/storage.cfn.yaml
        # creates only allows keys under its KeyPrefix (showbug unless changed): an unset prefix means
        # every upload fails with AccessDenied. Not a FAIL, because a bucket with another policy can
        # allow the root. Skipped for an S3-compatible store, where that policy does not apply.
        prefix = (
            getattr(s3, "key_prefix", "")
            if s3 is not None
            else (env.get("S3_KEY_PREFIX") or "").strip("/")
        )
        endpoint = (
            getattr(s3, "endpoint_url", None) if s3 is not None else env.get("S3_ENDPOINT_URL")
        )
        found = Findings()
        if not prefix and not endpoint:
            found.warn(
                "not set: objects go to the bucket root, and the policy made by infra/aws/storage.cfn.yaml "
                "only allows its KeyPrefix. Set it to the stack's KeyPrefix output"
            )
        report.emit(
            scope,
            "S3_KEY_PREFIX",
            found,
            "set" if prefix else "not set, which is fine for an S3-compatible endpoint",
        )

        found = Findings()
        key_id, secret = env.get("AWS_ACCESS_KEY_ID"), env.get("AWS_SECRET_ACCESS_KEY")
        if bool(key_id) != bool(secret):
            found.fail("only one of AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY is set")
        elif not key_id and not any(env.get(name) for name in AWS_CREDENTIAL_SOURCES):
            if prod or not (Path.home() / ".aws").is_dir():
                found.warn(
                    "no AWS credential source in the environment (boto3's default chain finds nothing): "
                    "a Fly machine has no instance role, so set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY"
                )
        report.emit(scope, "AWS credentials", found, "a credential source is visible")

    dev_secret = str(
        setting(
            settings, "dev_storage_secret", env.get("DEV_STORAGE_SECRET") or DEV_STORAGE_DEFAULTS[0]
        )
    )
    found = Findings()
    if prod:
        if dev_secret in DEV_STORAGE_DEFAULTS:
            found.fail(
                "is the default or the .env.example placeholder: it signs storage URLs, so anyone could forge them. Set a random value (openssl rand -hex 32)"
            )
        elif len(dev_secret) < 16:
            found.warn("is shorter than 16 characters")
    report.emit(
        scope,
        "DEV_STORAGE_SECRET",
        found,
        "the default is fine for development" if not prod else "not the default",
    )

    # --- Dashboard link in tickets
    base = env.get("DASHBOARD_BASE_URL")
    found = Findings()
    if prod:
        if not base:
            found.fail("not set: ticket links would point at http://localhost:3000")
        elif not is_http_url(base, https_only=True):
            found.fail("must be an https:// URL")
        elif any(is_local_host(host) for host in uri_hosts(base)):
            found.fail("points at this machine (localhost)")
    elif base and not is_http_url(base):
        found.warn("is not an http(s) URL")
    report.emit(
        scope, "DASHBOARD_BASE_URL", found, "https, not localhost" if prod else "default or valid"
    )

    # --- Ticket sinks (the environment-level ones; each project can also configure its own)
    linear_key, linear_team = env.get("LINEAR_API_KEY"), env.get("LINEAR_TEAM_ID")
    hook_url, hook_secret = env.get("TICKET_WEBHOOK_URL"), env.get("TICKET_WEBHOOK_SECRET")
    found = Findings()
    partial = found.fail if prod else found.warn
    if bool(linear_key) != bool(linear_team):
        partial(
            "Linear needs both LINEAR_API_KEY and LINEAR_TEAM_ID: with one of them it is ignored"
        )
    if bool(hook_url) != bool(hook_secret):
        partial("the webhook needs both TICKET_WEBHOOK_URL and TICKET_WEBHOOK_SECRET")
    if hook_url and prod and not is_http_url(hook_url, https_only=True):
        found.fail("TICKET_WEBHOOK_URL must be https://")
    if linear_key and linear_team and hook_url:
        found.warn("both Linear and the webhook are set: Linear wins and the webhook is never used")
    configured = bool(linear_key and linear_team) or bool(hook_url)
    report.emit(
        scope,
        "ticket sink",
        found,
        "configured"
        if configured
        else "no environment sink: tickets go to each project's own sink",
    )

    workers = env.get("TICKET_WORKERS")
    if workers is not None:
        found = Findings()
        if not re.fullmatch(r"[1-9][0-9]*", workers.strip()):
            found.fail(
                "must be a whole number of at least 1 (the worker crashes at start-up otherwise)"
            )
        report.emit(scope, "TICKET_WORKERS", found, "a positive integer")


# ---------------------------------------------------------------------------------------------
# Web checks (apps/web holds no database credentials: the waitlist form posts to the API)


def check_web(report: Report, prod: bool, web: Env) -> None:
    scope = "web"

    # The Mongo URL left the web app when the waitlist moved to the API (docs/deploy.md, "Waitlist").
    for name in ("MONGODB_URI", "MONGODB_DB", "WAITLIST_IP_SALT"):
        if web.get(name) or web.declared_empty(name):
            found = Findings()
            found.warn(
                "is set but nothing in the web app reads it now: remove it (the API stores the waitlist)"
            )
            report.emit(scope, name, found, "")

    urls = {name: web.get(name) for name in ("PUBLIC_API_URL", "NEXT_PUBLIC_API_URL")}
    if prod or any(urls.values()):
        found = Findings()
        for name, value in urls.items():
            if value and not is_http_url(value):
                found.warn(f"{name} is not an http(s) URL")
        if prod and not any(urls.values()):
            found.fail(
                "not set (nor PUBLIC_API_URL): a production build fails without it, and the "
                "waitlist form posts to it"
            )
        report.emit(
            scope,
            "NEXT_PUBLIC_API_URL",
            found,
            "an http(s) URL (the waitlist form, the demo and the dashboard use it)",
        )


# ---------------------------------------------------------------------------------------------
# --connect


def connect_check(report: Report, scope: str, uri: str, *, needs_replica_set: bool) -> None:
    try:
        from pymongo import MongoClient
        from pymongo.errors import OperationFailure, PyMongoError
    except ImportError:
        report.add(FAIL, scope, "connect", "pymongo is not importable (run through uv in apps/api)")
        return
    client = None
    try:
        client = MongoClient(
            uri.strip(), serverSelectionTimeoutMS=5000, appName="showbug-env-check"
        )
        hello = client.admin.command("hello")
        if "setName" in hello or hello.get("msg") == "isdbgrid":
            report.add(
                PASS, scope, "connect", "reachable, and it is a replica set (or a sharded cluster)"
            )
        elif needs_replica_set:
            report.add(
                FAIL,
                scope,
                "connect",
                "reachable but it is a standalone server: the API needs a replica set (scripts/dev-mongo.sh)",
            )
        else:
            report.add(
                PASS, scope, "connect", "reachable (a standalone server is enough for the waitlist)"
            )
    except OperationFailure as exc:
        report.add(
            FAIL,
            scope,
            "connect",
            f"the server refused the command: OperationFailure, code {exc.code}",
        )
    except PyMongoError as exc:
        report.add(FAIL, scope, "connect", f"could not connect: {type(exc).__name__}")
    except Exception as exc:  # a malformed URI that got past the shape checks
        report.add(FAIL, scope, "connect", f"could not connect: {type(exc).__name__}")
    finally:
        if client is not None:
            client.close()


# ---------------------------------------------------------------------------------------------
# Main


def read_env_file(path: Path) -> dict[str, str | None] | None:
    from dotenv import dotenv_values

    if not path.is_file():
        return None
    return dict(dotenv_values(path))


def load_settings(report: Report, use_dotenv: bool) -> object | None:
    """Settings.from_env() exactly as the API runs it, optionally without reading apps/api/.env."""
    if not use_dotenv:
        # config.py does `from dotenv import load_dotenv` and calls it inside from_env(). Replace it
        # before the import, so the name config.py binds is already the no-op.
        import dotenv
        import dotenv.main

        dotenv.load_dotenv = dotenv.main.load_dotenv = lambda *args, **kwargs: False
    sys.path.insert(0, str(API_DIR))
    try:
        import app.config as config

        if not use_dotenv and hasattr(config, "load_dotenv"):
            config.load_dotenv = lambda *args, **kwargs: False
        return config.Settings.from_env()
    except Exception as exc:
        report.add(
            FAIL,
            "api",
            "Settings",
            f"app.config.Settings.from_env() could not run: {type(exc).__name__}. "
            "Run this through uv in apps/api (cd apps/api && uv run python ../../scripts/env_check.py)",
        )
        return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check a Showbug environment. Prints PASS/WARN/FAIL per requirement, never a value.",
        epilog="Run from apps/api: cd apps/api && uv run python ../../scripts/env_check.py",
    )
    parser.add_argument("--env", choices=("development", "production"), default="development")
    parser.add_argument(
        "--connect",
        action="store_true",
        help="also ping MongoDB with the URIs that were read (needs network)",
    )
    parser.add_argument(
        "--no-dotenv", action="store_true", help="do not read apps/api/.env or apps/web/.env.local"
    )
    parser.add_argument(
        "--env-file", metavar="FILE", help="API variables: read FILE instead of apps/api/.env"
    )
    parser.add_argument(
        "--web-env-file",
        metavar="FILE",
        help="web variables: read FILE instead of apps/web/.env.local",
    )
    args = parser.parse_args()
    prod = args.env == "production"
    report = Report()

    # API environment: the file (if any) fills in what the real environment does not set.
    api_source = "process environment only"
    use_dotenv = not args.no_dotenv and not args.env_file
    if args.env_file:
        values = read_env_file(Path(args.env_file).expanduser())
        if values is None:
            report.add(FAIL, "api", "--env-file", "file not found")
        else:
            for name, value in values.items():
                if value is not None and name not in os.environ:
                    os.environ[name] = value
            api_source = "process environment + --env-file"
    elif use_dotenv:
        api_source = "process environment + apps/api/.env"

    settings = load_settings(report, use_dotenv)
    api_env = Env(os.environ)
    if settings is not None or not any(row[0] == FAIL for row in report.rows):
        check_api(report, prod, settings, api_env)

    # Web environment: a file only.
    web_path = (
        Path(args.web_env_file).expanduser()
        if args.web_env_file
        else (None if args.no_dotenv else WEB_ENV_DEFAULT)
    )
    web_values = None
    web_source = "no env file"
    if web_path is not None:
        web_values = read_env_file(web_path)
        if web_values is None and args.web_env_file:
            report.add(FAIL, "web", "--web-env-file", "file not found")
        elif web_values is not None:
            web_source = "--web-env-file" if args.web_env_file else "apps/web/.env.local"
    web_env = Env(web_values) if web_values is not None else None
    api_uri = (
        api_env.get("MONGODB_URI")
        if settings is None
        else (getattr(settings, "mongodb_uri", None) or None)
    )
    if web_env is not None:
        check_web(report, prod, web_env)
    elif not (args.web_env_file and web_values is None):
        report.add(
            WARN,
            "web",
            "env file",
            "not checked: no web env file (apps/web/.env.local, or pass --web-env-file FILE, e.g. from `vercel env pull`)",
        )

    if args.connect:
        if api_uri:
            connect_check(report, "api", str(api_uri), needs_replica_set=True)
        else:
            report.add(WARN, "api", "connect", "skipped: no MONGODB_URI")

    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    paint = {PASS: "32", WARN: "33", FAIL: "31"}
    print(f"Showbug environment check: {args.env}")
    print(f"  api: {api_source}")
    print(f"  web: {web_source}")
    print()
    width = max([len(row[2]) for row in report.rows] + [10])
    for level, scope, name, note in report.rows:
        tag = f"\033[{paint[level]}m{level}\033[0m" if color else level
        print(f"{tag}  {scope:<3}  {name:<{width}}  {note}")
    print()
    print(f"{report.count(FAIL)} FAIL, {report.count(WARN)} WARN, {report.count(PASS)} PASS")
    return 1 if report.count(FAIL) else 0


if __name__ == "__main__":
    sys.exit(main())
