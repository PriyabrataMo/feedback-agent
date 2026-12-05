# Usage and plans

What each organisation uses, month by month, and the plan it is measured against. Phase 1 of
`.audit/billing-plan.md`: tracking, plans and the Usage page. **Nothing is enforced.** A meter that passes its
plan's figure turns red and the dashboard says so, and reports keep working.

## Events

Every billable or costly fact is one row in `usage_events` (an ORG collection, project-aware, append-only). The
row's `_id` is `<kind>:<the fact's id>`, so writing the same fact twice is refused by the primary key. A retried
`/end`, the reaper racing `/end` and two workers on one job all count once.

| Kind | Key | Quantity | Written by |
|---|---|---|---|
| `session.started` | session id | 1 | `POST /sdk/sessions`, after the voice provider accepted the session |
| `voice.connected` | session id | 1 | the first realtime call that connects |
| `voice.seconds` | session id | seconds the call was open, clamped to the session's cap + 15 s | the reaper when the call ends; the finalize job if the reaper never saw it |
| `report.completed` | session id | 1 | `/end` (or the reaper closing it) for a session with a connected call and something said |
| `ai.summary` | session id | 1, with `prompt_tokens`, `completion_tokens` and `model` in `meta` | the summary worker |
| `storage.bytes` | session id | media + event bytes kept | when the session closes |
| `delivery.created` | delivery id | 1 | a delivery that succeeded (ticket, message or webhook) |
| `voice.tokens` | session id | total, with the per-modality counts in `meta.tokens` | `/end`, from the page's own `usage`; capped at 5,000,000 a session |
| `adjustment` | `evt_…` | ± any | `python -m app.cli usage-adjust` only |

- An event's fields never change, and the data layer refuses to update or delete one. A correction is a new
  `adjustment` event, mirrored to the org's audit log as `usage.adjusted` with the operator's reason.
- `report.completed`, `voice.tokens`, `storage.bytes` and `delivery.created` are written in the same transaction as the state
  change they count (the session ending, the delivery succeeding), so they land exactly when it does.
  `session.started`, `voice.connected`, `voice.seconds` and `ai.summary` are written in their own transaction and never fail the
  request: an error is logged (`showbug.usage`) and the request goes on. `usage-backfill` or `usage-adjust`
  repairs a gap.
- `voice.tokens` comes from the browser, so it is used for cost estimates only, never for a customer figure.
- Sessions in a public-demo project carry `demo: true` on their events and on the period's rollup.

## Periods

A period is a calendar month in UTC, `YYYY-MM`. An event belongs to the period of its `occurred_at`.

`usage_periods` holds one row per org and period, `_id` `<org>:<YYYY-MM>`, with the period's counters summed
(`sessions`, `voice_calls`, `voice_seconds`, `reports`, `ai_summaries`, `ai_prompt_tokens`,
`ai_completion_tokens`, `storage_bytes`, `deliveries`, `voice_tokens.*`) and the same per project under
`by_project.<project_id>`. Each event's `$inc` runs in the event's own transaction, so the rollup is always the
sum of its events; `usage-reconcile` and the tests check it.

Storage is the bytes recorded **this period**, not what is held in total: a month's storage figure is what that
month's sessions added.

## Plans

Plans are data: the `plans` collection (identity, read by id), seeded by migration 0013. Each has
`price_usd`, `reports_per_period`, `max_report_seconds`, `projects`, `seats`, `retention_days_choices`,
`org_daily_sessions` and `features`. `null` means no limit.

| Plan | Price | Reports a month | Longest report | Projects | Seats |
|---|---|---|---|---|---|
| Free | $0 | 20 | 3 min | 1 | 3 |
| Pilot (default) | $0 | 100 | 10 min | 10 | unlimited |
| Team | $59 | 150 | 5 min | 3 | unlimited |
| Business | $249 | 750 | 10 min | 10 | unlimited |
| Enterprise | $1,000 | 2,500 | 10 min | 50 | unlimited |

- `orgs.plan_id` names the org's plan. An org without one reads as **Pilot**; migration 0013 writes `pilot` on
  every org that existed, so changing the default later moves only orgs made after the change.
- `orgs.plan_overrides` changes one entitlement for one org (`reports_per_period: 300`). The page marks the plan
  "Adjusted" and the overridden figures "(set for you)".
- Both fields are `system_only`: no dashboard or API request can change them, only the operator commands below.
  Re-running the migration never overwrites an operator's edit to a plan row.

## The Usage page and API

**Settings → Usage** (`/dashboard/[orgId]/settings/usage`), owners and admins only. Members and viewers see a
notice instead, and the API answers them `403`.

- The plan, what it includes, and the period's dates.
- Meters for reports (against the plan), voice minutes, storage, deliveries, projects, seats and retention. A
  meter turns amber at 80% and red at 100%. Retention is a setting, so it never turns amber or red.
- Each project's share, six months of reports against the plan (the Insights chart, with a table), a month
  picker and **Export CSV**.
- A banner on the dashboard and the Usage page for owners and admins, this month only: at 80% of the reports
  included, and again at 100%.

`GET /api/v1/orgs/{org}/usage?period=YYYY-MM` (`getUsage`, scope `usage:read`, admin) returns the same figures;
`period` defaults to this month, and a malformed one answers `422 invalid_period`. The MCP server exposes it as
`get_usage`, and the CLI as `showbug usage [--period YYYY-MM]`.

## Estimated cost

`app/cost.py` turns a period's counters into an estimated cost in USD: realtime audio and text tokens (or
minutes, when there are no token counts), transcription, summaries, storage and email. Prices are settings:
`Prices` holds the defaults, and `COST_<FIELD>` overrides any of them for one environment, for example
`COST_REALTIME_AUDIO_IN=10` for a cheaper realtime model. Transcription is estimated as 50% of call minutes
(`COST_TRANSCRIPTION_SHARE`).

These are estimates for the operator. They are never shown to a customer or returned by the API.

## Operator commands

Run from `apps/api` with the environment's settings, like the other `python -m app.cli` commands.

```sh
python -m app.cli usage-report [--period YYYY-MM] [--org ORG] [--csv]
python -m app.cli usage-reconcile [--period YYYY-MM]
python -m app.cli usage-backfill --since YYYY-MM-DD [--org ORG]
python -m app.cli usage-adjust <org> <YYYY-MM> <meter> <delta> <reason…>
python -m app.cli plan-set <org> <free|pilot|team|business|enterprise>
python -m app.cli plan-override <org> <key>=<value>      # value "reset" removes the override
```

- `usage-report`: per org, the plan and its price, reports against included, sessions, voice minutes,
  storage, deliveries, estimated cost, cost per report and margin. Real organisations and the public demo are
  listed and totalled apart, so the demo's cost never hides inside a customer's.
- `usage-reconcile`: our voice calls, seconds and tokens for the period, customers and demo apart, to set beside
  the OpenAI usage page. It makes no OpenAI call.
- `usage-backfill`: events derived from sessions started, and deliveries done, since the date, each marked
  `meta.derived: true`. It uses the same ids as live recording, so running it again, or over a period live
  recording already covers, adds nothing.
- `usage-adjust`, `plan-set` and `plan-override` write the org's audit log (`usage.adjusted`,
  `org.plan_changed`, `org.plan_overridden`) with the actor `operator/cli`.

## Rollout, per environment

1. Deploy the build. Expand only: the running build never names the new collections.
2. `python -m app.cli migrate` runs 0013: creates `usage_events`, `usage_periods` and `plans`, seeds the plans and
   pins every existing org to Pilot.
3. `python -m app.cli usage-backfill --since <first day of the earliest month you want>` (for example the start
   of the current month). Safe to repeat.
4. Check: `usage-report --period <this month>` lists every org on Pilot with plausible figures, and
   `usage-reconcile` shows the demo apart from customers.
5. Move paying customers to their plan with `plan-set`, and any agreed exception with `plan-override`.
