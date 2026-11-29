# syntax=docker/dockerfile:1
#
# The Showbug API as a container. The build context is apps/api (this directory), not the repo root:
#
#   docker build -t showbug-api apps/api
#   docker run --rm -p 8000:8000 -e MONGODB_URI=... -e MONGODB_DB=showbug_app ... showbug-api
#
# What the image promises (docs/deploy.md has the full table of settings):
#   - the API listens on port 8000, on every interface
#   - GET /healthz answers 200 when the process is up. It does not look at MongoDB.
#   - settings come from environment variables only; the image holds no .env file and no secret
#   - it runs as a non-root user, and keeps its working files under /data (DATA_DIR)
#   - APP_ENV defaults to production. In production the API refuses to start while the database
#     migrations are behind, and it does not run them. Run `python -m app.cli migrate` from your own
#     machine or CI, as the showbug_migrator database user.
#
# Never built on the machine this file was written on (no Docker daemon there): run the build once
# before relying on it. What was checked is the dependency set. When this was written, every package in
# uv.lock had a prebuilt manylinux wheel for Python 3.12 on x86_64 and on aarch64, so the build needs no
# compiler. A dependency that ships no wheel would need build-essential installed in the builder stage.

# uv, taken from its own image so that no installer script is downloaded. Keep this in step with the
# uv you use locally (`uv --version`).
FROM ghcr.io/astral-sh/uv:0.12.10 AS uv

# --- builder: the virtualenv ------------------------------------------------------------------------
FROM python:3.12-slim AS builder

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Only the two dependency files are copied, so this layer is rebuilt only when they change, not when the
# code does. pyproject.toml says `package = false`: the project itself is not installed, only what it
# needs. --frozen installs exactly what uv.lock says and never rewrites it.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# --- runtime ----------------------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data \
    APP_ENV=production

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir /data \
    && chown app:app /data

WORKDIR /app
# The virtualenv was created at /app/.venv, and it is copied to the same path: its scripts name that path.
COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app app ./app

# The build this image belongs to (docs/releasing.md). Last, so a new number does not invalidate any layer above. The
# build workflow (scripts/build-images.sh) passes both; a plain `docker build` leaves them empty and /healthz says null.
ARG BUILD_NUMBER=""
ARG BUILD_COMMIT=""
ENV BUILD_NUMBER=$BUILD_NUMBER \
    BUILD_COMMIT=$BUILD_COMMIT

USER app

EXPOSE 8000

# python is the one tool this image is sure to have, so the check does not need curl.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]

# One process on purpose: the ticket worker runs inside it, and the dev session store is a SQLite file.
# --proxy-headers makes uvicorn believe X-Forwarded-For and X-Forwarded-Proto, but only from the
# addresses in FORWARDED_ALLOW_IPS (default 127.0.0.1). Behind a proxy (Caddy on AWS) the deploy sets it.
# --no-access-log: uvicorn's access line is plain text and carries the full path with its query string
# (a signed URL); app/logs.py writes one JSON line per request without either.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
