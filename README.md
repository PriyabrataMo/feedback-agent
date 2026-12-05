# Showbug

A "Report a problem" widget for web apps. A user shares the tab and talks to a voice agent; the team gets the
recording, a page replay, console and network diagnostics, the transcript, and a ticket with steps to reproduce.
Domain: showbugai.com. The repo and folder are still named `feedback-agent`.

The customer-facing docs are the in-app docs site at `/docs` (`apps/web/src/app/docs/`). Keep the repo docs
below consistent with it.

## Layout

| Path | What |
|---|---|
| `apps/api` | FastAPI: SDK endpoints, dashboard API, ticket worker. MongoDB for tenants, S3 for recordings. |
| `apps/web` | Next.js 16 (Cache Components): landing, dashboard, `/docs`, `/demo`. |
| `packages/sdk` | The widget: `loader.js` (button, passive context) and `session.js` (recorder, rrweb, voice agent). |
| `packages/react` | `<Showbug />` React component (not on npm yet). |
| `infra/aws` | One EC2 box (Docker + Caddy) for dev, preprod and prod, plus the S3 stack. See `docs/deploy.md`. |

## Run it locally

```bash
scripts/setup.sh          # tools, dependencies, env files, local MongoDB, SDK bundle, migrations
scripts/dev.sh            # MongoDB + API on :8000 + web on :3000
```

- Open `/login` (a dev sign-in is offered outside production), create an organisation and a project, or use
  `/demo`, a fake customer app with the widget embedded.
- Without `OPENAI_API_KEY` in `apps/api/.env` the voice agent is a mock: click Done to end.
- Tickets go to the tracker the API environment names: `LINEAR_API_KEY` + `LINEAR_TEAM_ID`, or
  `TICKET_WEBHOOK_URL` + `TICKET_WEBHOOK_SECRET`. With neither, tickets are `skipped`.
- Next.js here is v16; read `apps/web/node_modules/next/dist/docs/` before changing routing or caching.

## Quality

```bash
bun run quality           # API: ruff, mypy, pytest. Web: eslint, prettier, tsc
bun run build:sdk         # rebuild the widget into apps/web/public/sdk
```

Commits run the same checks through Husky and pre-commit.

## Docs

- `docs/integration.md`: installing the widget (short form of `/docs`).
- `docs/sdk-api.md`: the wire contract between the widget and the API.
- `docs/access-control.md`: who can do what, every route by role and API token (generated from the tests).
- `docs/pilot-onboarding.md`: onboarding a design partner, step by step.
- `docs/deploy.md`: the AWS deployment. `docs/journal.md`: decisions and open questions.
- Background: `docs/architecture.md`, `docs/tenancy.md`, `docs/tickets.md`, `docs/s3-storage.md`.
