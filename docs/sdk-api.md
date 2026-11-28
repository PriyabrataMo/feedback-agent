# SDK API

The wire contract between the widget (`packages/sdk`) and the API's data plane (`apps/api/app/routes/sdk.py`,
auth in `app/http.py`). This file describes what the code does today; if they disagree, fix whichever is wrong.

## One report

```
Start         POST /api/v1/sessions                   session id, time limit, the voice provider's short-lived secret
every 5 s     POST /api/v1/sessions/{id}/upload-url   a URL to PUT one video chunk to (the SDK then PUTs it)
every 5 s     POST /api/v1/sessions/{id}/events       one batch of rrweb replay events
Done          POST /api/v1/sessions/{id}/end          transcript, page context, usage; the ticket is queued
tab closes    POST /api/v1/sessions/{id}/end          the same call with keepalive (diagnostics dropped if > 60 KB)
```

## Who may call

Every call sends `X-Public-Key: pk_…` and the browser's `Origin`. JSON bodies, camelCase keys, no cookies.

1. The key must name an active key whose project and organisation are active. Otherwise `401 invalid_key`.
2. `Origin` must be in the project's allowed origins (normal form `scheme://host[:port]`, see
   `app/tenancy/origins.py`). Otherwise `403 origin_not_allowed`.
3. Session calls: the session must belong to the key's project (`404 not_found`), still be active
   (`409 session_ended`) and inside its time limit plus 60 s (`410 session_expired`).

Key and project lookups are cached for 30 seconds, so revoking a key, pausing a project or editing origins
or limits takes up to 30 seconds. `Origin` is a browser control, not authentication; quotas and revoking the
key are what contain a script that fakes it.

## CORS

- A preflight (`OPTIONS /api/v1/…`) gets `204` with `Access-Control-Allow-Origin: <origin>` if any project
  allows that origin; otherwise no CORS headers.
- Successful answers reflect the `Origin`. Allowed methods: `GET, POST, PUT, OPTIONS`; headers:
  `Content-Type, X-Public-Key`; `Access-Control-Max-Age: 600`.
- `403 origin_not_allowed` carries no CORS headers, so the browser shows a CORS error. `401 invalid_key`
  carries them when the origin is known to some project, so the widget can say reporting is off.

## Endpoints

### `POST /sessions`

Body `{"url": "<page URL>", "user": {"userId", "accountId", "plan"}}`. The URL is stored without query
string; user fields are cut to 200 characters. Answer `201`:

```json
{"sessionId": "ses_9f3a1c27b04d5e68", "maxSessionSeconds": 180,
 "realtime": {"provider": "openai", "model": "gpt-realtime", "clientSecret": "…",
              "expiresAt": 1761400000, "connectUrl": "https://api.openai.com/v1/realtime/calls?model=…",
              "instructions": "…"}}
```

`429 rate_limited` when the project's hourly or 30-day count is reached (checked under a lock, before the
provider call). `502 realtime_unavailable` if the voice provider fails; the reserved slot is released.

### `POST /sessions/{id}/upload-url`

Body `{"seq": 0, "contentType": "video/webm;codecs=vp8,opus"}`. Answer `{"url", "key"}`: a presigned `PUT`
valid for 5 minutes for `<org>/<project>/<session>/media/<seq>.webm|mp4`. The signed `Content-Type` is exactly
`video/webm` or `video/mp4`; the SDK must send that, not the recorder's full type. Errors: `400 bad_seq`
(`seq` not 0 to 100,000), `429 session_quota` (over 600 URLs per session).

### `POST /sessions/{id}/events`

Body `{"seq": 0, "events": [ …rrweb events… ]}`, at most 1,000,000 bytes (`413 too_large`). Stored as NDJSON
at `…/events/<seq>.ndjson`. Errors: `400 bad_json`, `400 bad_request`, `429 session_quota` (over 400
batches).

### `POST /sessions/{id}/end`

Body `{"transcript": [{"role", "text", "at"}], "context": {…}, "usage": {…}}`. Kept: 200 transcript turns of
4,000 characters; 100 console logs and 100 network requests; 50 console errors and failed requests; 10 clicks;
30 navigations. Answer `{"ok": true}`. Repeating `/end` on an ended session is a no-op that re-queues a failed
ticket. Accepted up to one hour after the session's deadline.

## Errors

`{"error": "<code>"}` with `Cache-Control: no-store`. What the widget shows:

| Status | Widget message |
|---|---|
| 401 | "Reporting is turned off on this site right now." |
| 429 | "Too many reports right now. Try again in a few minutes." |
| anything else | "Something went wrong. Please try again." |

## Limits

Per project (`app/tenancy/limits.py`, set in the dashboard): `max_session_seconds` 180 (30 to 600),
`max_sessions_per_hour` 30 (0 to 300), `max_sessions_per_month` 1,000 over 30 days (0 to 10,000),
`max_sessions_per_ip_hour` 10 (0 to 60, stored but not enforced yet). Per session: 600 upload URLs, 400
event batches.

## Known gaps

- The per-IP limit is not enforced.
- No cancel endpoint: once started, a report can be ended but not discarded.
- Session ids are the only session credential after `POST /sessions`; they are 64-bit random and tied to the
  key's project.
