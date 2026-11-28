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
- `403 origin_not_allowed` and `401 invalid_key` carry them when the origin is known to some project (the only
  origins a preflight lets through), so the widget can say why: this site is not allowed for the key, or reporting
  is off. A site no project allows is stopped at the preflight: the page gets no answer to read, and the widget
  says it could not reach Showbug.

## Endpoints

### `POST /sessions`

Body `{"url": "<page URL>", "user": {"userId", "accountId", "plan"}}`. The URL is stored without query
string; user fields are cut to 200 characters. Answer `201`:

```json
{"sessionId": "ses_9f3a1c27b04d5e68", "maxSessionSeconds": 180,
 "realtime": {"provider": "openai", "model": "gpt-realtime", "clientSecret": "", "expiresAt": 0,
              "connectUrl": "/api/v1/sessions/ses_9f3a1c27b04d5e68/realtime", "instructions": "…"}}
```

`connectUrl` is where the SDK sends its WebRTC offer (below); no provider credential is ever sent to the page.
Refusals (all checked under a lock, before the session exists): `429 rate_limited` when the project's hourly or
30-day count is reached; `429 org_daily_limit` and `503 capacity` when the organisation's or the platform's
daily ceiling is (see `docs/tenancy.md`); `429 ip_limited` when this client address has used the project's
`max_sessions_per_ip_hour`. The widget words each of them.

### `POST /sessions/{id}/realtime`

The relay for the voice agent. Body: the WebRTC SDP offer, `Content-Type: application/sdp` (at most 64,000
bytes). Answer `201` with the provider's SDP answer. The API opens the call itself and hangs it up at the
session's deadline plus 15 s, or when the session ends. One call per session: `409 already_connected` for a
second offer, `400 bad_request` for text that is not an SDP offer (which does not use up the call),
`502 realtime_unavailable` if the provider fails, or opens a call without saying which (the API could not hang it up, so it is not handed over); not retried, the session goes on without the agent,
`409 session_ended` / `410 session_expired` once the session is over.

### `POST /sessions/{id}/upload-url`

Body `{"seq": 0, "contentType": "video/webm;codecs=vp8,opus", "size": 412345}`. `size` is the chunk's length in
bytes, 1 to 4,000,000. Answer `{"url", "key"}`: a presigned `PUT` valid for 5 minutes for
`<org>/<project>/<session>/media/<seq>.webm|mp4`. Two headers are signed: `Content-Type` is exactly `video/webm`
or `video/mp4` (the SDK must send that, not the recorder's full type), and `Content-Length` is `size`, so S3
stores exactly that many bytes and refuses any other length. A browser sets `Content-Length` from the `Blob` it
sends, so the SDK declares `blob.size` and sends nothing else. Errors: `400 bad_seq` (`seq` not 0 to 100,000),
`400 bad_size` (`size` missing, not a whole number, or outside 1 to 4,000,000), `429 session_quota` (over 600
URLs, or over 100 MB of declared video, per session; a refused request counts nothing).

### `POST /sessions/{id}/events`

Body `{"seq": 0, "events": [ …rrweb events… ]}`, at most 1,000,000 bytes (`413 too_large`). Stored as NDJSON
at `…/events/<seq>.ndjson`, one JSON object a line; an event that is not an object is dropped. Errors:
`400 bad_json`, `400 bad_request`, `429 session_quota` (over 400 batches, or over 64 MB of stored replay, per
session).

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
| 403 `origin_not_allowed` | "This site isn't allowed to send reports. The site owner can add it in Showbug." |
| no answer | "We couldn't reach Showbug from this page. Check your connection. If you run this site, make sure it is allowed in Showbug." |
| 429 `ip_limited` | "You've started several reports from this network recently. Please try again later." |
| 429 `org_daily_limit` | "Reporting is unavailable for today on this site. Please try again tomorrow." |
| 503 `capacity` | "Reporting is at capacity right now. Please try again later." |
| other 429 | "Too many reports right now. Try again in a few minutes." |
| anything else | "Something went wrong. Please try again." |

When the session's time limit ends it, the widget says so ("The session time limit was reached") instead of an error.

## Limits

Per project (`app/tenancy/limits.py`, set in the dashboard): `max_session_seconds` 180 (30 to 600),
`max_sessions_per_hour` 30 (0 to 300), `max_sessions_per_month` 1,000 over 30 days (0 to 10,000),
`max_sessions_per_ip_hour` 10 (0 to 60; per client address and project, counted per clock hour). Above the
projects, per 24 hours: `ORG_DAILY_SESSIONS` 200 per organisation and `PLATFORM_DAILY_SESSIONS` 500 for the platform.
Per session: 600 upload URLs, 400
event batches, 100 MB of video (no chunk over 4 MB) and 64 MB of replay (a 600 s session at the ceiling is about
55 MB of video and 7 MB of replay). Reading it back is streamed: the dashboard's video comes from the stored
chunks one byte range at a time and its replay one batch at a time, so a large session cannot exhaust the API's memory.

## Known gaps

- No cancel endpoint: once started, a report can be ended but not discarded.
- Session ids are the only session credential after `POST /sessions`; they are 64-bit random and tied to the
  key's project.
