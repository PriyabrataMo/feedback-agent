#!/usr/bin/env bash
# The API for the e2e run, on an empty database. Its settings come from the environment that
# playwright.config.ts sets, so that no file of the developer's can reach a test run.
set -euo pipefail

cd "$(dirname "$0")/.."
bash scripts/mongo.sh up
rm -rf .data/api
mkdir -p .data/api

cd ../apps/api
exec uv run --frozen uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$E2E_API_PORT"
