# SDK API

The wire contract between the Showbug SDK, which runs in a pilot's web page, and the API's data plane.
The server (`apps/api/app/routes/sdk.py`, `app/tenancy/sdk_auth.py`) and the client
(`packages/sdk/src/api.ts`, `calls.ts`, `config.ts`, `beacon.ts`) are both written to this document. Where
code and document disagree, the document is right and the code has a bug.

The SDK runs in a page anyone can read, so every caller is treated as hostile: a copied public key must
cost a pilot a bounded amount, and must never reach another pilot's data. The reasoning is in
[tenancy.md](tenancy.md); this file is the exact shapes, orders and numbers. The numbers in the tables under
[Limits](#limits) are checked against `apps/api/app/tenancy/limits.py` by `tests/test_docs_limits.py`.

Contents: [Conventions](#conventions) · [One report, start to finish](#one-report-start-to-finish) ·
[Who may call](#who-may-call) · [Endpoints](#endpoints) · [CORS](#cors) · [Session states](#session-states) ·
[Errors](#errors) · [What the SDK does with an answer](#what-the-sdk-does-with-an-answer) ·
[Limits](#limits) · [Quotas](#how-quotas-are-counted) · [Stored session](#the-stored-session) ·
[Never](#what-the-server-never-does) · [Gaps](#known-gaps)

## Conventions

| | |
|---|---|
| Base | `/api/v1`. Paths are exact: a trailing slash is a plain `404 not_found`, never a redirect (a redirect would break a CORS request). |
| Format | UTF-8 JSON with camelCase keys. A request field the server does not know is ignored; a response field the client does not know must be ignored. Changes inside v1 only add. |
| Credentials | `X-Public-Key: pk_…` on every call. `X-Session-Token: sst_…` on every call after `POST /sessions`. Browsers add `Origin` themselves. The one exception is the [page-unload beacon](#the-page-unload-beacon). |
| Cookies | None. The SDK sends `credentials: "omit"`; the server never sets a cookie and never sends `Access-Control-Allow-Credentials`. |
| Errors | `{"error": "<code>"}` and nothing else, with the status listed under [Errors](#errors). The code is a stable snake_case word. Nothing the client sent, and nothing a provider or the database said, is ever in a response body. |
| Caching | Every response, success or failure, carries `Cache-Control: no-store`. A route cannot override it. |
| Content types | A request with a body is `application/json` (parameters such as `charset` are fine); anything else is `415 unsupported_media_type`. `POST …/end` also accepts `text/plain`, which is what a page-unload beacon sends. |
| Ids and tokens | A session id is `ses_` and 16 lowercase hex digits; a session token is `sst_` and 43 URL-safe characters; a public key is `pk_` and 6 to 64 of `A-Za-z0-9_-`. A value of any other shape is refused before the database is read. |
| Time | The server's clock only. Nothing in a request can move a deadline. |

## One report, start to finish

```
page load     GET  /config                      is the widget on for this key and origin?
Report        POST /sessions                    session id, session token, the voice provider's short-lived secret
every 5 s     POST /sessions/{id}/upload-url    a URL to PUT one recorded chunk to (the SDK then PUTs it)
every 5 s     POST /sessions/{id}/events        one replay segment
Done          POST /sessions/{id}/end           transcript, page context, usage; the ticket is queued
Cancel        POST /sessions/{id}/cancel        the recording is deleted
tab closes    POST /sessions/{id}/end           the same call, sent as a beacon, credentials in the body
```

## Who may call

Every call except `OPTIONS` is checked in this order, and the first failure is the answer. Steps 2 to 4
read only the key, project and organisation rows the key names; nothing else is read until they pass.

| # | Check | Fails with |
|---|---|---|
| 1 | The route and method exist | `404 not_found`, `405 method_not_allowed` (with `Allow`) |
| 2 | `X-Public-Key` is well-formed and names an `active` key | `401 invalid_key` (a malformed key is refused without a database read) |
| 3 | `Origin` is present and, [normalised](#origins), is in the key's project's `allowed_origins` | `403 origin_not_allowed` |
| 4 | The project and its organisation are `active` | `403 project_disabled`; `GET /config` answers `200` with `enabled: false` instead |
| 5 | Session calls: the id and `X-Session-Token` are well-formed and `{id, sha256(token)}` matches a session of this project | `404 not_found` |
| 6 | Session calls: the session [accepts this call](#session-states) | `409 session_closed`, `410 session_expired` |
| 7 | The body: media type, then size, then JSON, then fields | `415`, `413 too_large`, `400 bad_json`, `400 bad_request`, `400 bad_seq`, `400 bad_content_type` |
| 8 | The budget or quota the call spends | `429 rate_limited`, `429 session_budget_exceeded` |
| 9 | The work itself | `502 realtime_unavailable`, `503 unavailable`, `500 internal` |

Two rules follow from this order:

- Step 3 comes before step 4, so a page that is not on a project's list can never learn that the project is
  suspended. It also comes before any tenant row is read for steps 5 and 6.
- Step 5 is one answer for four causes: a wrong token, another project's session, a session that does not
  exist, and an id that is not an id. A session id alone is worth nothing.

A body is only read after step 6, so a closed session never makes the server read a megabyte. The size limit is
applied to `Content-Length` first and again to the bytes actually received.

### Origins

`Origin` is a browser control, not authentication: any script can send any value. What it stops is another
website's visitors using a pilot's key from their own browsers. What contains abuse by scripts is the quotas,
the per-session token, the kill switch (revoking a key or suspending a project takes effect on the next
request) and, later, a signed launch grant on `POST /sessions`.

Origins are compared in one normal form, `scheme://host[:port]`, produced by `normalize_origin` in
`app/tenancy/origins.py` and used both when the dashboard stores `allowed_origins` and when the data plane
compares: scheme `http` or `https`; host lower-cased, an internationalised host in its punycode form; the
default port (80 for `http`, 443 for `https`) dropped; no path, query, fragment or credentials; no wildcards;
the literal `null` never matches. Anything that does not normalise matches nothing.

## Endpoints

### `GET /config`

```
GET /api/v1/config
X-Public-Key: pk_demo123
Origin: https://app.example.com

200  {"enabled": true, "maxSessionSeconds": 180}
```

- `enabled` is true when the key, the project and the organisation are all active. A disabled project answers
  `200` with `enabled: false`, so the widget stays hidden without a warning on the pilot's page.
- `maxSessionSeconds` is the project's current limit.
- It spends no quota. Volume is the edge's job (see [gaps](#known-gaps)).
- A bad key or an unlisted origin is answered without CORS headers (see [CORS](#cors)), which the browser reports
  as a network error. The SDK retries twice and then logs one console warning that names the likely causes.

### `POST /sessions`

```
POST /api/v1/sessions
X-Public-Key: pk_demo123
Origin: https://app.example.com
Content-Type: application/json

{"url": "https://app.example.com/billing?tab=invoices",
 "user": {"userId": "u_42", "accountId": "acme", "plan": "pro"}}

201  {"sessionId": "ses_9f3a1c27b04d5e68",
      "sessionToken": "sst_…",
      "maxSessionSeconds": 180,
      "realtime": {"provider": "openai", "model": "gpt-realtime", "clientSecret": "…",
                   "expiresAt": 1761400000, "connectUrl": "…", "instructions": "…"}}
```

- Body at most `MAX_SMALL_BODY_BYTES`. Both fields are optional.
- `url` is stored after `mask_url` (`app/urls.py`): origin and path only; the query, credentials and an ordinary
  fragment are dropped, a route-like hash (`#/settings`) is kept; anything that is not `http(s)`, or has
  whitespace or control characters, becomes the empty string.
- `user` is an object or `null`. `userId`, `accountId` and `plan` are each kept when they are a string or a
  whole number (not a boolean), as a string of at most 200 characters; every other key is dropped. The server
  does not verify them. They are labels the pilot's page chose, shown on the ticket and never used to decide
  what anyone may do.
- `sessionToken` is returned once. The server keeps only its SHA-256; the SDK keeps the token in memory only.
- `maxSessionSeconds` is fixed for this session when it is created. The deadline is `started_at +
  maxSessionSeconds`, and the session accepts calls until `GRACE_SECONDS` after that.
- `realtime` is the voice provider's own short-lived credential for the browser. The platform's provider API key
  never leaves the server. Its shape is `ClientSession.to_api()` in `app/realtime/__init__.py`.

Creating a session charges quota and calls the provider, in this order, and **a create that is refused or fails
leaves no row and no charge**:

1. Claim the project's per-address, per-hour and per-month counters ([Quotas](#how-quotas-are-counted)). A
   counter at its limit: `429 rate_limited` with `Retry-After`, and any counter already claimed is released.
2. Insert the session row (`status: active`, the deadline, the token's hash).
3. Call the voice provider. **Any** exception, not only an HTTP error, is a failure.
4. On failure: delete the row, release the counters, log the exception with its traceback, and answer
   `502 realtime_unavailable`. The response never contains the provider's text.

If the process dies between steps 2 and 4, an `active` row whose token was never delivered is left. It is marked
`abandoned` at its deadline plus grace, and its one charged slot stands: a leak of at most one slot per crash.

### `POST /sessions/{id}/upload-url`

```
POST /api/v1/sessions/ses_9f3a1c27b04d5e68/upload-url
X-Public-Key: pk_demo123
X-Session-Token: sst_…
Origin: https://app.example.com
Content-Type: application/json

{"seq": 7, "contentType": "video/webm;codecs=vp9,opus"}

200  {"url": "https://bucket.s3.eu-west-1.amazonaws.com/…", "contentType": "video/webm"}
```

- Body at most `MAX_SMALL_BODY_BYTES`.
- `seq` is a JSON whole number from 0 to `MAX_ROUTE_SEQ` (not a boolean, a fraction or a numeric string); anything
  else, or a missing `seq`, is `400 bad_seq`. Asking again for the same `seq` is allowed (it is how a retry gets a
  fresh URL) and replaces the object.
- `contentType` is what the browser's recorder reported. The server reads only the type before any `;`, matches
  `video/webm` or `video/mp4` case-insensitively, and refuses anything else (missing, not a string, not short
  printable ASCII, any other type) with `400 bad_content_type`. A client that reads an empty
  `MediaRecorder.mimeType` sends `video/webm`.
- **The server signs its own value, not the client's.** The response's `contentType` is the bare type the URL was
  signed for. The SDK must `PUT` the chunk with `Content-Type` equal to that string and no other signed header:
  object storage includes a signed content type in the signature, and an upload that says anything else is
  refused. The object key is chosen by the server (`<org>/<project>/<session>/media/<seq, 6 digits>.<webm|mp4>`),
  is not returned, and is not influenced by anything but the validated `seq` and the extension.
- The URL is good for `UPLOAD_URL_TTL_SECONDS`. The local development backend returns a path starting with `/`
  (`/api/v1/storage/…`), which the SDK resolves against its API base; a hosted bucket returns an absolute URL.
- Each URL counts against the session's `SESSION_MAX_MEDIA_URLS`.

### `POST /sessions/{id}/events`

```
POST /api/v1/sessions/ses_9f3a1c27b04d5e68/events
…credential headers as above…
Content-Type: application/json

{"seq": 3, "events": [ {"type": 2, "data": {…}, "timestamp": 1761400100000}, … ]}

200  {"ok": true}
```

- Body at most `MAX_EVENTS_BODY_BYTES` (`413 too_large`).
- `seq` as for `upload-url` (`400 bad_seq`); `events` must be a list (`400 bad_request`). The server does not
  interpret the events: they are rrweb replay data, stored verbatim as one NDJSON object per segment at
  `<prefix>/events/<seq, 6 digits>.ndjson`. Sending the same `seq` again replaces the segment.
- Segments may be missing (the SDK drops a failed one and moves on). Nothing downstream may assume the
  sequence is gapless.
- Each call counts against the session's `SESSION_MAX_EVENT_SEGMENTS` and `SESSION_MAX_EVENT_BYTES`.

### `POST /sessions/{id}/end`

```
POST /api/v1/sessions/ses_9f3a1c27b04d5e68/end
…credential headers as above…
Content-Type: application/json

{"transcript": [{"role": "agent", "text": "What went wrong?", "at": 1761400001000}, …],
 "context": {"consoleLogs": […], "networkRequests": […], "consoleErrors": […],
             "failedRequests": […], "clicks": […], "navigations": […]},
 "usage": {"inputTokens": 1200, "outputTokens": 340},
 "endReason": "user"}

200  {"ok": true}
```

`endReason` is one of `user`, `agent`, `timeout`, `share-stopped`, `page-unload`, `error`. Anything else, or
nothing, is stored as `unknown`: a report is never lost over a label.

**What the server keeps.** The client is untrusted, so the server does not store the body. It builds a new
document from the fields below and drops everything else. "Last N" means the final N entries; a value that is
not a list counts as empty, and an entry that is not an object is skipped. `at` is a finite number (not a
boolean, `NaN` or infinity), otherwise 0.

| Field | Kept | Per entry |
|---|---|---|
| `transcript` | last 200 | `role` is `agent` when it is exactly that, else `user`; `text` is a string of at most 4000 characters, else `""`; `at` |
| `context.consoleLogs` | last 100 | `level` string of at most 20 characters (default `log`); `message` string of at most 1000; `at` |
| `context.networkRequests` | last 100 | `type` is `xhr`, else `fetch`; `method` upper-cased, at most 10 characters (default `GET`); `url` cut at the first `#` and then at the first `?`, at most 300 characters; `status` a whole number 0 to 999, else 0; `durationMs` clamped to 0 to 3 600 000; `at` |
| `context.consoleErrors` | last 50 | like `consoleLogs`. If none survive, the last 50 `consoleLogs` entries whose level is not `debug`, `log` or `info` |
| `context.failedRequests` | last 50 | like `networkRequests`. If none survive, the last 50 `networkRequests` whose status is 0 or at least 400 |
| `context.clicks` | last 10 | `selector` string of at most 300; `text` string of at most 100; `url` through `mask_url`, left out when empty; `at` |
| `context.navigations` | last 30 | `url` and `from` through `mask_url`; `title` string of at most 300; `at` |
| `usage` | | only finite numbers survive; objects nest to depth 3, with at most 30 keys per object and keys of at most 40 characters; everything else is dropped |

A `context` that is missing or not an object is stored as `null`. The clicks rule is tighter than the first
server's, which stored click entries as the client sent them.

The body is at most `MAX_END_BODY_BYTES` (`413 too_large`). The first `/end` wins: it atomically moves the session
from `active` to `ended`, stores the above, sets the ticket status to `pending` and wakes the ticket worker. A
later `/end` for the same session, with the same or a different body, answers `200 {"ok": true}` and stores and
queues nothing, so a retry or a beacon that follows a successful end is harmless. (A beacon that arrives before
the full end is therefore what gets stored; its `endReason` says `page-unload`.)

#### The page-unload beacon

`navigator.sendBeacon` cannot set headers, so a page that is closing sends `/end` with its credentials in the
body (`packages/sdk/src/beacon.ts`):

```
POST /api/v1/sessions/ses_9f3a1c27b04d5e68/end
Origin: https://app.example.com
Content-Type: text/plain;charset=UTF-8

{"publicKey": "pk_demo123", "sessionToken": "sst_…", "transcript": […], "context": {…},
 "usage": {…}, "endReason": "page-unload"}
```

- Body credentials (`publicKey`, `sessionToken`) are read only on `/end`, and only when **both** credential
  headers are absent. If either header is present, the headers are the only credentials and the body's
  credential fields are ignored; the two are never mixed. On every other endpoint they are ignored.
- The `Origin` check is unchanged: a browser sends `Origin` on this cross-origin POST, and the request is
  refused like any other if it is missing or not listed.
- A request with no headers is read with the smaller `MAX_BEACON_BODY_BYTES` cap (browsers cap beacons at 64 KiB
  anyway; the SDK stays under 60 000 bytes), so an anonymous caller can make the server read at most that much.
  If it cannot be read as a JSON object with a well-formed `publicKey`, the answer is the same as for any request
  without a usable key: `401 invalid_key`. Past the cap it is `413 too_large`.
- The credential fields are removed before anything is stored, and are never logged.
- `text/plain` and `application/json` are both parsed as JSON on this endpoint. A `text/plain` string body is a
  CORS-safelisted request, which is why no preflight happens and why the page can unload in time.

### `POST /sessions/{id}/cancel`

```
POST /api/v1/sessions/ses_9f3a1c27b04d5e68/cancel
…credential headers as above…
Content-Type: application/json

{}

200  {"ok": true}
```

Body at most `MAX_SMALL_BODY_BYTES`; the SDK sends `{}` with `keepalive`. The reporter chose to discard the report,
so everything they contributed goes:

1. Atomically move the session from `active` to `cancelled` (so no new upload URL or segment is accepted).
2. Delete every object under the session's prefix, and remove the page URL, user agent, end-user labels,
   transcript, context and usage from the row. What stays is a tombstone: ids, prefix, token hash, status,
   timestamps, the provider's name and the budget counters. A cancelled session keeps its quota charge.
3. Answer `200`. If the object store cannot be reached the row is already `cancelled`, so the answer is
   `503 unavailable` and the same call can simply be repeated (the SDK repeats it).

Repeating a cancel on a `cancelled` session runs step 2 again and answers `200`. An upload URL that was already
issued stays valid until its own expiry and cannot be revoked, so a chunk can still land up to
`UPLOAD_URL_TTL_SECONDS` after the cancel; the ticket worker's sweeper deletes a cancelled session's objects a
second time once that window has passed.

## CORS

Browsers need these headers to read an answer, and they are also how the platform refuses another website.

- **Preflight** (`OPTIONS` on any `/api/v1` path): answered `204` when `Origin`, normalised, appears in the
  `allowed_origins` of some `active` project; otherwise `403 origin_not_allowed` with no CORS headers. A
  preflight carries no key, so "some project allows this origin" is the only question it can ask.
- **Actual requests:** once step 3 of [Who may call](#who-may-call) has passed, every response carries CORS
  headers, including later errors and an unexpected `500`. A request that fails steps 1 to 3 carries none, which
  a browser reports to the page as a network error.

| Header | Value |
|---|---|
| `Access-Control-Allow-Origin` | the request's `Origin`, only when it is allowed |
| `Vary` | `Origin` |
| `Access-Control-Allow-Methods` | `GET, POST, PUT, OPTIONS` (preflight) |
| `Access-Control-Allow-Headers` | `Content-Type, X-Public-Key, X-Session-Token` (preflight) |
| `Access-Control-Max-Age` | `600` (preflight) |
| `Access-Control-Expose-Headers` | `Retry-After` |

Dashboard routes send no CORS headers at all: the browser reaches them only through the dashboard's own
server (see [tenancy.md](tenancy.md#dashboard-api-control-plane)).

The chunk `PUT` goes to the bucket, not to the API. The bucket's own CORS rule must allow `PUT` with a
`Content-Type` header from every origin that may record (see [storage-plan.md](storage-plan.md)).

## Session states

A session is `active` until exactly one thing happens to it: the reporter's `/end`, the reporter's `/cancel`, or
the sweeper finding that it never ended. The deadline is `started_at + maxSessionSeconds`; calls stay open until
`GRACE_SECONDS` after it, so a recording that stops exactly at the cap can still deliver its last chunk and its
`/end`.

| The session is | `upload-url`, `events` | `end` | `cancel` |
|---|---|---|---|
| `active`, before deadline + grace | accepted | accepted: becomes `ended` | accepted: becomes `cancelled` |
| `ended` | `409 session_closed` | `200`, nothing changes | `409 session_closed` |
| `cancelled` | `409 session_closed` | `409 session_closed` | `200`, content deleted again |
| `abandoned`, or `active` past deadline + grace | `410 session_expired` | `410 session_expired` | `410 session_expired` |

A repeat of the call that closed the session answers `200` whatever the time, because a retry can straddle the
deadline. Status words: `abandoned` is set by the sweeper (purpose `session_sweeper`) on a session that is still
`active` after its deadline plus grace; it never comes back.

## Errors

The body is always `{"error": "<code>"}`. Codes written `*` are shared with the dashboard API.

| Status | Code | Means | Extra |
|---|---|---|---|
| 400 | `bad_json` | the body is not valid JSON (also `NaN`, infinity, or nesting beyond the parser's limit) | |
| 400 | `bad_request` | valid JSON of the wrong shape or type | |
| 400 | `bad_seq` | `seq` is not a whole number from 0 to `MAX_ROUTE_SEQ` | |
| 400 | `bad_content_type` | `contentType` is not a webm or mp4 recording type | |
| 401 | `invalid_key` | the key is missing, malformed, unknown or revoked, or a beacon carried no usable one | |
| 403 | `origin_not_allowed` | `Origin` is missing or not on the project's list | |
| 403 | `project_disabled` | the project or its organisation is suspended or being deleted | |
| 404 | `not_found` * | no such route, or a session that is missing, foreign, malformed or has a different token | |
| 405 | `method_not_allowed` * | | `Allow` |
| 409 | `session_closed` | the session was already ended or cancelled | |
| 410 | `session_expired` | past the deadline plus grace, or marked abandoned | |
| 413 | `too_large` * | the body is over the limit for this call | |
| 415 | `unsupported_media_type` * | the body is not `application/json` (`text/plain` is also accepted on `/end`) | |
| 429 | `rate_limited` * | a per-address, per-hour or per-month quota is spent | `Retry-After` |
| 429 | `session_budget_exceeded` | this session has used up its event segments, event bytes or upload URLs | |
| 500 | `internal` * | a bug; the traceback is in the server's log, not in the response | |
| 502 | `realtime_unavailable` | the voice provider could not be reached or refused | |
| 503 | `unavailable` * | MongoDB or the object store could not answer | `Retry-After: 5` |

`Retry-After` on a `429 rate_limited` is the whole seconds until the counter that refused rolls over, at least 1:
the next UTC hour, or for the monthly limit the first of the next UTC month. `session_budget_exceeded` has none,
because waiting does not help.

## What the SDK does with an answer

| Answer | Retried? | Meaning to the SDK |
|---|---|---|
| no response (offline, blocked by CORS, timed out) | yes | status 0 |
| any 5xx | yes | a server problem |
| `429` | yes, except `session_budget_exceeded` | |
| `409` | no | the session is closed: stop, send nothing more |
| `401`, `404`, `410` | no | the session is gone: stop recording and tell the reporter it ended unexpectedly |
| any other 4xx | no | final |

| Call | Timeout | Retries after the first attempt |
|---|---|---|
| `GET /config` | 20 s | 2, after 1 s and 3 s |
| `POST /sessions` | 30 s | none: a second attempt could open a second session |
| `upload-url` and the `PUT` | 20 s, 30 s | 2, after 0.5 s and 1 s, asking for a fresh URL each time |
| `events` | 20 s | none: replay is best effort and the recording is the source of truth |
| `end` | 20 s | 3, after 0.5 s, 1.5 s and 4 s |
| `cancel` | 20 s | 2, after 0.5 s and 1.5 s |

`end` and `cancel` are safe to repeat because they are idempotent. The worst case for `end` (every attempt
timing out) is longer than `GRACE_SECONDS`; past it the session is `410 session_expired` and the report is lost.

## Limits

Every number a caller can run into. Written once in `app/tenancy/limits.py`; `tests/test_docs_limits.py` fails
if a value here differs from it, if a constant is missing here, or if one is listed that does not exist.

<!-- limits-table: constants -->

| Constant | Value | Meaning |
|---|---|---|
| `GRACE_SECONDS` | 60 | Seconds after a session's deadline during which its token, uploads and `/end` still work |
| `MAX_ROUTE_SEQ` | 100000 | Highest `seq` a route accepts. Storage can hold 999 999; this is the stricter, deliberate cap |
| `MAX_SMALL_BODY_BYTES` | 8192 | Request body for create, `upload-url` and `cancel` |
| `MAX_EVENTS_BODY_BYTES` | 1000000 | Request body for one replay segment |
| `MAX_END_BODY_BYTES` | 256000 | Request body for `/end` with headers |
| `MAX_BEACON_BODY_BYTES` | 65536 | Request body for `/end` with no credential headers (read before the caller is known) |
| `SESSION_MAX_EVENT_SEGMENTS` | 400 | Replay segments one session may store |
| `SESSION_MAX_EVENT_BYTES` | 20000000 | Replay bytes one session may store |
| `SESSION_MAX_MEDIA_URLS` | 600 | Upload URLs one session may be given |
| `UPLOAD_URL_TTL_SECONDS` | 300 | How long an upload URL works |

The session budgets are sized from the SDK's 5-second cadence: a 600-second session, the platform ceiling, needs
about 130 segments and, counting two retries of a chunk's URL, about 400 URLs. They leave room for that and stop
a script that holds a session token from being a free upload endpoint.

A project's own limits live in `projects.limits` and are chosen by an organisation admin, so they can only move
inside the platform's range. For a count, 0 means "none allowed", a way to pause new sessions without
suspending the project. A stored value that is missing, not a whole number, or outside the range is read as the
default or pulled to the nearest bound, never as "no limit".

<!-- limits-table: project -->

| Limit | Default | Floor | Ceiling | Meaning |
|---|---|---|---|---|
| `max_session_seconds` | 180 | 30 | 600 | Length of one session. A shorter one cannot hold a conversation |
| `max_sessions_per_hour` | 30 | 0 | 300 | Sessions the project may start per UTC hour |
| `max_sessions_per_month` | 1000 | 0 | 10000 | Sessions the project may start per UTC month |
| `max_sessions_per_ip_hour` | 10 | 0 | 60 | Sessions one client address may start on this project per UTC hour |

## How quotas are counted

A public key can be copied out of a page, so starting a session spends a counter. Counters are documents in
`usage_counters`, with `_id = <project>:<kind>:<bucket>:<subject>`:

| Kind | Bucket (UTC) | Subject |
|---|---|---|
| `session_hour` | `YYYYMMDDHH` | empty |
| `session_month` | `YYYYMM` | empty |
| `ip_hour` | `YYYYMMDDHH` | a keyed hash of the client address and the project |

A counter is claimed by one conditional upsert, `update_one({_id, count: {$lt: limit}}, {$inc: {count: 1},
$setOnInsert: …}, upsert=True)`. If the row exists and is at its limit, the filter does not match, the upsert
tries to insert the same `_id`, and the duplicate-key error means "limit reached". Two requests racing for the
last slot cannot both win. Counters are removed by a TTL index once their window is over.

The client address is the socket peer unless `TRUSTED_PROXY_HOPS` says how many proxies sit in front of the API,
in which case it is the matching entry of `X-Forwarded-For` counted from the right. Without that setting the
header is ignored, so it cannot be used to dodge the per-address limit. Only a keyed hash of the address is
stored, so the stored value cannot be reversed by trying every address.

The per-session budgets work the same way, as conditional `$inc`s on the session's own `budget` counters, so
they hold under concurrency.

## The stored session

One document in `sessions` is the session, its tombstone after a cancel, and the ticket job. Fields the data
layer's validator requires or types are marked; the rest are written by the routes and the ticket pipeline and
need no migration to change.

| Field | Set by | Notes |
|---|---|---|
| `_id`, `org_id`, `project_id` | create | required; the org and project come from the key, never from the request |
| `prefix` | create | required; always `<org_id>/<project_id>/<_id>`, enforced by the validator; every object of the session is under it; immutable |
| `session_token_hash` | create | required; SHA-256 of the token, hex; a secret, never returned or logged; immutable |
| `status` | routes, sweeper | required; `active`, `ended`, `abandoned` or `cancelled` |
| `started_at`, `deadline_at` | create | required, dates; immutable |
| `ended_at`, `cancelled_at` | end, cancel | date or `null` |
| `ticket_status` | end, ticket worker | `null` before the end, then one of `pending`, `creating`, `created`, `failed`, `skipped`, `review`, `rejected`. The ticket pipeline owns what they mean |
| `transcript` | end | array |
| `context`, `usage`, `end_reason` | end | sanitised as above; `end_reason` is an `endReason` value or `unknown` |
| `url`, `user_agent`, `end_user` | create | masked page URL; at most 512 characters of `User-Agent`; the end-user labels |
| `realtime_provider` | create | the provider's name |
| `budget` | uploads, events | counters behind the per-session budgets |

The client's address, the plaintext session token and the public key's secret half (there is none) are never
stored on the row.

## What the server never does

- Take an organisation, project or storage key from a request. Tenancy is derived from the public key, and every
  object key is built from ids the server already holds.
- Sign a client-chosen content type, or let a client choose or learn an object key's directory.
- Put a client's text, a provider's message, a driver's message or a stack trace in a response.
- Log or store a session token, a request body, or the credential fields of a beacon.
- Answer a failed key or origin check with CORS headers.
- Let a response be cached.
- Spend the provider's money before the quota has been claimed, or keep the quota charge after the provider failed.

## Known gaps

- **A presigned upload cannot cap an object's size.** A holder of a session token can `PUT` a very large object
  to a URL it was given. What bounds it: the 300-second URL life, the per-session URL budget, and bucket-level
  alarms and lifecycle rules. A presigned `POST` with a `content-length-range` condition would close it and is
  weighed in [storage-plan.md](storage-plan.md); it would change the `upload-url` response, so it needs an SDK
  release.
- **`Origin` is not authentication.** See [Origins](#origins).
- **`GET /config` and preflights spend no quota.** Volume limits belong at the edge in front of the API.
- **A cancelled session's object can reappear** for up to `UPLOAD_URL_TTL_SECONDS` after the cancel, until the
  sweeper's second delete.
- **Replay segments are stored as received.** The SDK masks inputs, `data-private` regions and the URLs it emits;
  the server does not scrub the replay, so a link target in the initial DOM snapshot keeps its query string.
- **The first `/end` wins**, so a truncated beacon that arrives before the full end is what is stored.
- **A report whose network outage outlasts the grace period is lost**; the chunks already uploaded stay under an
  `abandoned` session.
