# Pilot onboarding: one design partner

Runbook for the founder. Written on 2026-10-25 against the checkout as it stood that day. That checkout is not ready for a partner: section 0 lists what has to be true first. Where a step needs something that does not exist yet, the step says so.

| Mark | Meaning |
|---|---|
| (code) | read from the file or identifier named next to it |
| (checked) | run on 2026-10-25 against a local copy of the API in production mode (`APP_ENV=production`, no OpenAI key, local disk storage). Not against a deployed API |
| (guess) | reasoned from the code or from how browsers behave; not tested |
| UNCONFIRMED | depends on something that does not exist yet, or that nobody has run |

Placeholders: `<API_ORIGIN>` the API with scheme (for example `https://api.example.com`); `<WEB_ORIGIN>` the Vercel site that serves `/sdk/loader.js`; `<PARTNER_ORIGIN>` one origin of the partner's app; `<PUBLIC_KEY>` the `pk_...` of the partner's project; `ORG_ID` and `PROJECT_ID` the ids the CLI prints; `<BUCKET>`, `<REGION>`, `<PREFIX>` the AWS stack outputs (`infra/aws/README.md`). Run commands from the repo root unless a block starts with `cd`.

## 0. Gates

Do not invite a partner until G0 to G3 pass and G4 has passed once with a throwaway project (section 7).

| Gate | Must be true | State on 2026-10-25 |
|---|---|---|
| G0 | The deployed API runs in production mode, with a real agent | Unknown until deployed. `APP_ENV` unset means development (code: `config.py`) |
| G1 | The API serves projects and sessions from MongoDB, so what the CLI creates is what the API accepts | **Not true** (code, below) |
| G2 | The built-in demo project is not served | **Not true** (checked, below) |
| G3 | The SDK files on `<WEB_ORIGIN>` and the API speak the same protocol | Unknown until deployed. The SDK sources are mid-change |
| G4 | Recording chunks reach S3 | UNVERIFIED. A failure is likely (below) |

None of these calls creates a session.

```sh
# G0: production mode and a real agent
curl -s -o /dev/null -w '%{http_code}\n' <API_ORIGIN>/api/v1/admin/sessions   # 404. 200 = development mode: every session of every project, no login
curl -s <API_ORIGIN>/healthz                                                  # {"ok":true,"realtime":"OpenAIProvider"}. MockProvider = no OPENAI_API_KEY

# G1: the API knows the partner's key and origin (run after section 3)
curl -s -w '\n%{http_code}\n' -X POST <API_ORIGIN>/api/v1/sessions -H 'Content-Type: application/json' -d '{}' \
  -H 'X-Public-Key: <PUBLIC_KEY>' -H 'Origin: https://example.invalid'        # 403 {"error":"origin_not_allowed"}. 401 {"error":"invalid_key"} = key unknown to the API
curl -si -X OPTIONS <API_ORIGIN>/api/v1/sessions -H 'Origin: <PARTNER_ORIGIN>' \
  -H 'Access-Control-Request-Method: POST' | grep -i '^access-control-allow-origin'   # <PARTNER_ORIGIN>. Empty value = no project lists that origin

# G2: the demo project is gone
curl -s -w '\n%{http_code}\n' -X POST <API_ORIGIN>/api/v1/sessions -H 'Content-Type: application/json' -d '{}' \
  -H 'X-Public-Key: pk_dev_demo' -H 'Origin: https://example.invalid'         # 401 {"error":"invalid_key"}. 403 origin_not_allowed = the demo project is still served

# G3: both sides are the same generation
curl -s <WEB_ORIGIN>/sdk/loader.js <WEB_ORIGIN>/sdk/session.js | grep -c -i 'x-session-token'   # 0 = old protocol (grep exits 1 on 0)
curl -s -o /dev/null -w '%{http_code}\n' <API_ORIGIN>/api/v1/config \
  -H 'X-Public-Key: <PUBLIC_KEY>' -H 'Origin: <PARTNER_ORIGIN>'               # 404 = old API, 200 = new. Want 0 with 404, or 1 or more with 200
```

**G1.** (code) `apps/api/app/main.py` sets `app.state.projects = projects or dev_registry()` and keeps sessions in SQLite at `DATA_DIR/sessions.db`. Nothing outside `app/db` and `app/tenancy` imports the MongoDB layer yet (searched 2026-10-25). Until `main.py` is rewired:
- A project made by the CLI has no effect on the running API. The only key it knows is `pk_dev_demo`, for `http://localhost:3000` and `http://127.0.0.1:3000`.
- Sessions, transcripts and ticket state sit on the API machine's disk. On Fly that disk is replaced at each deploy unless a volume is mounted at `DATA_DIR`.
- `delete-org` works on MongoDB and cannot reach that disk, or the S3 objects written under the current key layout (`infra/aws/README.md`, "Key layout").

**G2.** (checked) With `APP_ENV=production`, `POST /api/v1/sessions` with `X-Public-Key: pk_dev_demo` and `Origin: http://localhost:3000` returned 201. The key and the origin are in the repo, and any script can send them, so anyone can open up to 30 sessions an hour on your OpenAI bill. G1 removes the cause.

**G3.** The SDK sources add `GET /api/v1/config`, an `X-Session-Token` header, `POST /sessions/{id}/cancel` and `endReason` on `/end` (`docs/tenancy.md`, "SDK protocol"). The checked-in API has none of them and its CORS preflight allows only `Content-Type, X-Public-Key` (checked). A new SDK against the old API fails in the browser; an old SDK against the new API sends no session token. Deploy API and web from the same commit. The bundle built locally on 2026-10-25 is the old protocol.

**G4.** (code) `routes/sdk.py` signs each upload URL for `video/webm` or `video/mp4`; `s3.py` signs `ContentType`; `session.ts` PUTs with the recorder's own `mimeType`, which in Chrome is `video/webm;codecs=vp8,opus`. An offline probe with fake keys showed `content-type` among the signed headers; real S3 was not tried. Expected symptom on S3: every chunk fails with 403 `SignatureDoesNotMatch`, the panel still ends with "Thank you! Your report was sent." with "(N chunk(s) failed to upload)" appended, and the bucket has no `media/` objects. The local storage backend is not affected. `docs/s3-storage.md` says the SDK sends the signed value; the code says otherwise.

## 1. Before the call

### Collect from the partner

| Ask | Why |
|---|---|
| Every origin the widget will run on: scheme, host, and port if not the default. Staging and production separately | Exact-match allow-list, section 2 |
| Where tickets go: a Linear team in their workspace, or an HTTPS endpoint that verifies our HMAC signature | One destination per project. See "Where tickets go" |
| Which screens the widget will be on, and which screens show data that must never be recorded | The video is a copy of the tab. See "Data they must not capture" |
| Their Content-Security-Policy, if any | Section 5 |
| An owner contact (email) | `--owner-email` |
| Who may use the widget in the pilot | `docs/mvp-security-plan.md` section 15, P0 item 8: restrict the first pilot to controlled accounts. The widget has no switch of its own, so ask the partner to put the script tag behind their own flag for named internal users or for staging |

### Auth model

- The widget sends `X-Public-Key: pk_...` and the browser adds `Origin`. The API answers 401 `invalid_key` for an unknown key and 403 `origin_not_allowed` unless the `Origin` string is exactly one of the project's allowed origins (code: `http.py`, `authenticate_sdk`).
- The public key is meant to sit in the page source. It is not a secret.
- The origin check stops other websites' visitors from using the key in their browsers. A script can send any `Origin`, so it does not stop a script. What limits a script: 30 sessions per project per hour (checked; `docs/tenancy.md` plans 1000 a month and 10 per client address an hour), and revoking the key (section 8). The 180 s session length is enforced by the SDK in the browser; the API only refuses media uploads after the deadline plus 60 s (checked). Set a spend cap on the OpenAI project (`docs/setup-checklist.md`).
- Nobody logs in. `Showbug.identify({userId, accountId, plan})` values are supplied by the page and stored as given, cut to 200 characters each (code: `routes/sdk.py`, `_clean_user`). They prove nothing about who the user is.
- The operator has no HTTP surface in production: the admin routes answer 404 when `APP_ENV` is production (checked). The operator works through the CLI with `MONGODB_URI` in the shell.
- The partner's staff cannot log in anywhere: there is no dashboard, and the owner invite has nothing to accept it (section 3).

### Where tickets go

- A ticket is created when the session ends, at the project's sink: Linear (`teamId`, optional label ids) or a signed webhook (`X-Feedback-Signature: sha256=...`). Details: `docs/tickets.md`. No review step runs between the end of a session and the ticket.
- UNCONFIRMED: how a CLI-created project gets its sink. The CLI contract has no option for it. `LINEAR_*` and `TICKET_WEBHOOK_*` feed only the built-in dev project (code: `projects.py`). A project without a sink gets ticket status `skipped`: the report is stored, no ticket is created. Ask for the command, or check `--help`, before the call.
- UNCONFIRMED: `projects.review_required` is a required field with no CLI flag and no approve command. If it is true and the worker follows `docs/tenancy.md`, tickets wait in `review` and nothing releases them. The first test report shows which it is (section 7).
- The ticket has a "recording link" of the form `{DASHBOARD_BASE_URL}/dashboard/{sessionId}`. No hosted dashboard exists, so the link is dead. Recordings come out of S3 by hand (section 7).
- Abandoned sessions (tab closed without Done) produce no ticket (`docs/tickets.md`).

### Data they must not capture

- The video is raw pixels of the shared tab. Whatever is visible while recording is stored and goes to nobody's review first. Masking applies to the replay and the ticket text, not to the video (section 6).
- Tell them to keep the widget off screens showing card data, health data, credentials, government ids, or anything they may not send to a processor. `docs/mvp-security-plan.md` section 14: for PCI, PHI, financial credentials and similar, the policy is exclusion, not redaction.
- The widget has no route exclusion and no way to hide or remove itself (code: `loader.ts`; `window.Showbug` has only `identify`). The partner's page can only decide whether to load the script at all. On a single-page app that loads it once, the widget stays on every screen reached by in-app navigation, so exclusion means a separate build or page for the sensitive area, or a flag that leaves the tag out. Any field can be hidden from the replay with `data-private`, never from the video.
- Console output is redacted in the browser on a best-effort basis only (section 6). Ask them not to log tokens or user objects.

## 2. Allowed origins

- Matching is exact string equality on the `Origin` header (code: `origin not in project.allowed_origins`). No wildcards, no normalisation. `https://app.example.com`, `https://www.example.com`, `https://app.example.com:8443` and `http://app.example.com` are four different origins. An origin has no path and no trailing slash.
- Each preview or staging domain is its own origin. The database allows up to 50 origins per project, 253 characters each (code: validator in `db/migrations/m0001_init.py`).
- Get the full list before `create-project`. The contract has no command to change origins or add a key afterwards. To add one later, `create-project` again with the whole list and have the partner swap the key; the old project keeps its sessions.
- Make a second project in the same org for staging and for localhost origins, with no sink or a test sink. Limits and the sink are per project, so staging tests then neither use production quota nor open tickets in the partner's real tracker.
- The same origins must also be in the bucket's CORS rules, because the browser uploads recording chunks straight to S3 from the partner's page. Re-run the stack deploy with the full `CorsAllowedOrigins` list (`infra/aws/README.md`, "Deploy"). Check:

```sh
curl -si -X OPTIONS "https://<BUCKET>.s3.<REGION>.amazonaws.com/<PREFIX>/x" \
  -H "Origin: <PARTNER_ORIGIN>" -H "Access-Control-Request-Method: PUT" \
  -H "Access-Control-Request-Headers: content-type" | grep -i -E '^HTTP|^access-control'
# 200 and access-control-allow-origin: <PARTNER_ORIGIN>. 403 = origin missing from CorsAllowedOrigins. us-east-1: host is <BUCKET>.s3.amazonaws.com
```

## 3. Create the org and project

The operator CLI, `apps/api/app/cli.py`, does not exist yet. The commands below follow the contract it is being built to. `docs/tenancy.md` ("Operations") plans a different set: it adds `list-orgs`, `suspend-org`, `resume-org` and `purge`, says `delete-org` only marks the org `deleting`, and has no `create-project` or `rotate-key`. Run `cd apps/api && uv run python -m app.cli --help` first and correct this runbook where it differs. Command output below is UNCONFIRMED for the same reason.

Do this section, and sections 8 and 9, in a terminal tab you close afterwards. Step 1 exports production credentials; a dev server, `pytest` or `bun run dev` started from the same shell would inherit them, and the web waitlist and the API both read `MONGODB_URI` and `MONGODB_DB`.

```sh
cd apps/api

# 1. Point the CLI at production. Settings.from_env() reads apps/api/.env only for variables that are not
#    already exported, so a missing export silently falls back to the dev database.
set -a; . ~/secrets/showbug/prod-api.env; set +a     # a file outside the repo; quote values containing & $ ? or spaces
export APP_ENV=production

# 2. Read back what the CLI will use. Prints no secret.
uv run python -c "from app.config import Settings; s = Settings.from_env(); print(s.environment, s.mongodb_db, s.mongodb_uri is not None, s.secrets_key is not None)"
# expect: production showbug_app True True. Anything else: stop.

# 3. Schema, then integrity (production never migrates at start-up)
uv run python -m app.cli migrate
uv run python -m app.cli verify                      # exit 1 = findings

# 4. Org and owner invite
uv run python -m app.cli create-org --name "<PARTNER_NAME>" --owner-email <OWNER_EMAIL>
# note ORG_ID and the one-time invite link. It is shown once.

# 5. Project, with every origin from section 2
uv run python -m app.cli create-project --org ORG_ID --name "<APP_NAME>" \
  --origin <PARTNER_ORIGIN> --origin <STAGING_ORIGIN>
# note PROJECT_ID and <PUBLIC_KEY>
```

Nothing accepts the invite today: there is no accept route in `apps/api/app/routes` and no page in `apps/web/src` (searched 2026-10-25). `docs/tenancy.md` plans `POST /api/v1/invites/accept` and a dashboard, and gives an invite a lifetime of 7 days (planned; not enforced by anything today). The widget does not need an account. Keep the link; do not send it, and do not promise a login.

Count what exists for the org (reads only; the URI comes from the environment, never the command line):

```sh
ORG_ID=ORG_ID mongosh --nodb --quiet --eval '
const db = connect(process.env.MONGODB_URI).getSiblingDB(process.env.MONGODB_DB);
const org = process.env.ORG_ID;
const counts = { orgs: db.orgs.countDocuments({ _id: org }) };
for (const c of ["projects", "project_keys", "sessions", "memberships", "invites", "usage_counters", "audit_events"])
  counts[c] = db.getCollection(c).countDocuments({ org_id: org });
printjson(counts);'
```

Right after step 5 expect `orgs: 1`, `projects: 1` (2 with a staging project), at least 1 `project_keys`, `memberships` and `invites` as the CLI creates them, and `sessions: 0`. Then run the G1 and G2 checks from section 0. For a session's ticket state:

```sh
PROJECT_ID=PROJECT_ID mongosh --nodb --quiet --eval '
const db = connect(process.env.MONGODB_URI).getSiblingDB(process.env.MONGODB_DB);
db.sessions.find({ project_id: process.env.PROJECT_ID }, { status: 1, ticket_status: 1, ticket_url: 1, ticket_error: 1, started_at: 1 })
  .sort({ started_at: -1 }).limit(5).forEach(printjson);'
```

Field names come from the collection validator and `docs/tickets.md`. The worker that writes them is not wired to MongoDB yet, so UNCONFIRMED.

## 4. Embed snippet

```html
<script src="<WEB_ORIGIN>/sdk/loader.js" data-key="<PUBLIC_KEY>" data-api="<API_ORIGIN>"></script>
```

- `data-key` is required. Without it the loader logs `[showbug] missing data-key on the script tag` and renders nothing.
- `data-api` is the API origin, no trailing slash. When it is left out the API is assumed to be the script's own origin, which is wrong here because the API is not on `<WEB_ORIGIN>`.
- It must be a classic script. The loader reads `document.currentScript`, which is null in `type="module"`. Put it at the end of `<body>`.
- Optional, after the loader has run and before the user clicks Start:

```html
<script>
  window.Showbug && window.Showbug.identify({ userId: "u_123", accountId: "a_9", plan: "pro" });
</script>
```

All three fields are optional strings. Pass ids, not names or emails.
- `loader.js` is about 9 KB. It draws the button and keeps page context. `session.js` (about 190 KB, with the recorder and rrweb) is fetched with a cross-origin `import()` on the first click of Start, so `<WEB_ORIGIN>/sdk/session.js` must answer with `Access-Control-Allow-Origin`. Nothing in the repo sets that header (`apps/web/next.config.ts` has no `headers()`, there is no `vercel.json`), and whether Vercel adds it on its own is UNVERIFIED. Check from your side:

```sh
curl -sI -H 'Origin: <PARTNER_ORIGIN>' <WEB_ORIGIN>/sdk/session.js | grep -i '^access-control-allow-origin'
# a line naming the origin or * = fine. Nothing = the import fails in the partner's page: Start ends with "Something went wrong."
```

- The files are not versioned or hashed: every web deploy changes what the partner loads, and Subresource Integrity cannot be used.

## 5. Customer-side CSP

Applies only if the partner sends a CSP. They add these to the directives they already have; they do not replace their policy. Nothing here has been run in a browser. Have them ship the additions as `Content-Security-Policy-Report-Only` first and read the console.

| Directive | Add | Basis | Why |
|---|---|---|---|
| `script-src` | `<WEB_ORIGIN>` | derived from code | `loader.js` is a classic script from `<WEB_ORIGIN>/sdk/`; `session.js` is imported from the same folder (`new URL("session.js", scriptUrl)`) |
| `script-src` with nonce or `'strict-dynamic'` | the nonce on the snippet's tag | guessed | `strict-dynamic` should trust the `import()` made by a nonced script and ignore host sources. Not tested |
| `connect-src` | `<API_ORIGIN>` | derived from code | every API call (`apiBase`, from `data-api`) |
| `connect-src` | `https://api.openai.com` | derived from code | the API returns `connect_url` `https://api.openai.com/v1/realtime/calls?model=...` and the SDK posts the WebRTC offer there with `fetch` |
| `connect-src` | `https://<BUCKET>.s3.<REGION>.amazonaws.com` (`https://<BUCKET>.s3.amazonaws.com` in us-east-1) | derived from code, host form from an offline presign probe | media chunks are PUT straight to the bucket. rrweb events go through the API, not S3. Bucket names have no dots, so the host is virtual-hosted style |
| `style-src` | `'unsafe-inline'` | derived from code, browser behaviour guessed | the widget's `<style>` is created inside its shadow root through `innerHTML` and cannot carry a nonce. The button's position is set through the CSSOM, which CSP does not block |
| `require-trusted-types-for 'script'` | must not be enforced | derived from code, behaviour guessed | `loader.ts` assigns `innerHTML` at two sites; enforcement would throw |
| WebRTC media | nothing | guessed | `connect-src` does not govern ICE or media streams |
| `img-src`, `media-src`, `font-src`, `frame-src` | nothing | guessed | nothing in `packages/sdk/src` loads from them. rrweb's internals were not audited |
| `worker-src` | probably nothing | guessed | the bundle holds an inline `blob:` Worker constructor from rrweb's canvas recorder. The SDK does not enable canvas recording (`record()` options in `session.ts`), so it should not run. If the console names `worker-src` or `blob:`, add `blob:` |
| `Permissions-Policy` | must not deny `display-capture` or `microphone` for the page | derived from code (the APIs used), header behaviour guessed | `getDisplayMedia` and `getUserMedia`. A refusal closes the panel with no message (see section 7). In an iframe the embedding page needs `allow="display-capture; microphone"`; iframes are untested |
| page protocol | HTTPS (or `localhost`) | derived from code | both capture APIs need a secure context |

## 6. Privacy: what is captured

What the user sees before Start (code: `loader.ts`, the `.consent` paragraph):

> You'll be asked to share this tab and your microphone. A voice assistant (powered by an AI provider) will ask a few questions. Your screen video, audio, a replay of the page, and recent console/network diagnostics are recorded so the team can fix the problem. Network bodies, headers, and URL query values are not recorded. Fields marked private are hidden from the replay only, not from the video.

Two imprecisions: "URL query values are not recorded" holds for page, navigation and request URLs, but `href` and `src` values inside the replay can carry query strings (known gap, `docs/tickets.md`); and "an AI provider" does not name OpenAI. `docs/mvp-security-plan.md` sections 13 and 14 want the provider named in the notice and a DPA and subprocessor list. Neither exists yet, so the partner's own privacy notice has to name OpenAI, and OpenAI's current retention terms for the realtime and chat endpoints should be re-read before the call (UNVERIFIED).

All of the below is (code), from `packages/sdk/src`, `apps/api/app`, `docs/tickets.md`. None of it was observed in a browser.

| Data | How it is captured | Where it goes | Masking | In a ticket |
|---|---|---|---|---|
| Video of the shared tab. The mic and the agent's voice are mixed into one audio track; tab audio is off | `MediaRecorder` on the `getDisplayMedia` stream; WebM, VP8/Opus, 600 kbps, 5 s chunks | S3, one object per chunk: `media/000000.webm`, `000001.webm`, ... | **None.** `data-private`, input masking and URL masking do not touch pixels or audio | No. The link to it is dead |
| Voice | microphone over WebRTC to OpenAI; also inside the video's audio | OpenAI realtime; S3 (in the video); the transcript text in the session record | None | The transcript excerpt (most recent ~4 KB), yes |
| Frames for the agent | JPEG, 768 px wide, quality 0.6, at most one per 4 s, only when the view changed by at least 4% | OpenAI, as images in the realtime conversation. Not uploaded to the API or S3 | None | No |
| Replay (rrweb events) | DOM snapshots and changes | the API, then S3: `events/000000.ndjson`, ... | all input values masked; `[data-private]` subtrees blocked and their text masked; other text, links and attributes recorded as they are; `href` and `src` can carry query strings; the page URL in the replay's Meta event is masked | No |
| Console (last 100 logs, 50 errors), network (last 100 requests, 50 failed), last 10 clicks, last 30 navigations | in-memory buffers from the moment the loader runs; sent when the session ends | the session record, then the ticket | URLs cut to origin and path, plus a route-style `#/route` without its query, in the browser and again on the server. No headers, no bodies. Console text is redacted in the browser only, best effort; each message is cut to 1000 characters. A click records the first 60 characters of the element's text; clicks inside `[data-private]` are skipped | Console errors, failed requests (status 0 or 400 and up), last clicks: yes |
| End-user ids from `identify` | page-supplied | the session record | none | Yes, as given |
| Page URL and browser | current URL (masked as above) and the `User-Agent` header | the session record | URL as above | Yes |

Console redaction: values under keys named authorization, cookie, password, passwd, secret, token, api key or credit card become `[REDACTED]`; so do Bearer tokens and `key=value` forms (`context.ts`). Anything else the partner logs reaches the ticket, cut to 1000 characters.

Outside the partner's browser, the data reaches:
- OpenAI: voice and frames during the session; after it, the transcript and context in a chat-completions call for the summary (`gpt-4o-mini` by default; with no `OPENAI_API_KEY` a deterministic summary is used and nothing is sent).
- AWS S3: the video chunks and the replay.
- The partner's tracker (Linear, or their webhook): the ticket text.

Kept out of tickets: video, audio, the replay, URL query strings, network headers and bodies, and input values. The ticket does contain whatever the user says aloud, so a spoken secret ends up in the transcript excerpt.

## 7. Test the first report

Run it twice: on a throwaway org with a local page, then on the partner's staging once they have embedded the snippet. For the first run: the throwaway project lists `http://localhost:8080`, and the bucket's CORS list includes it.

While G1 is open (section 0), the deployed API knows no project the CLI creates. It accepts only `pk_dev_demo`, from `http://localhost:3000` or `http://127.0.0.1:3000`. Then do the first run like this:
- Stop your own dev server so port 3000 is free, serve the page below with `python3 -m http.server 3000` and use `data-key="pk_dev_demo"`. Wherever the steps say 8080, read 3000. Add `http://localhost:3000` to the bucket's CORS list.
- Skip the throwaway org and every mongosh query: the session is on the API's disk, and the ticket goes to the sink named by `LINEAR_*` or `TICKET_WEBHOOK_*` in the API's environment.
- The local demo page needs no test page: `NEXT_PUBLIC_API_URL=<API_ORIGIN> bun run dev` from the repo root, then open `http://localhost:3000/demo`. It loads the SDK from your local build (`bun run build:sdk`), which has to be the same generation as the deployed API (G3).
- This tests the deployed API, the bucket and the ticket sink. It does not test a partner's project, key or origin.

Test page, saved as `index.html` and served from its folder with `python3 -m http.server 8080`:

```html
<!doctype html><meta charset="utf-8"><title>Showbug smoke test</title>
<input placeholder="type MASKTEST-1234 here">
<p data-private>PRIVATE-TEXT-1</p>
<a href="/?token=SECRET-QUERY-1">link with a query (do not click)</a>
<button onclick="console.error('showbug-test-error')">console error</button>
<button onclick="fetch('/no-such-path')">failing request</button>
<script src="<WEB_ORIGIN>/sdk/loader.js" data-key="<PUBLIC_KEY>" data-api="<API_ORIGIN>"></script>
```

Open `http://localhost:8080/?token=SECRET-QUERY-1#/settings` in desktop Chrome.

1. A "Report a problem" button appears at the bottom right. If not, open the console. `[showbug] missing data-key on the script tag`: the snippet is wrong. A CSP violation: section 5. With the in-flight SDK, a hidden button plus `[showbug] The report button is hidden because the widget configuration could not be loaded` means `GET /config` refused the key or origin.
2. Click it. The panel shows the consent text. Click Start. Chrome asks to share a tab (choose "This tab"), then for the microphone. Choosing a window or screen stops the session. In the current bundle a refusal, a cancel or a stop closes the panel with no message.
3. The status reads "Recording. Describe the problem." Click "console error" and "failing request". Type `MASKTEST-1234` into the input. Do not click the link: a full page load ends the session. Say: "The save button does nothing. I expected a confirmation. Reference ZEBRA-4417." Answer the agent's questions briefly. Do not say the masked strings aloud. Click Done.
4. The status goes to "Wrapping up...", "Saving your report...", then "Thank you! Your report was sent." If "(N chunk(s) failed to upload)" is appended, G4 failed: check the content-type note in section 0, then bucket CORS. If it says "Something went wrong." with a detail in brackets, read the detail.
5. Within about a minute the ticket appears at the sink. In the session query from section 3 `ticket_status` should end as `created`. `review`, `failed` or `skipped` each point back to section 1, "Where tickets go".

Ticket, all must hold:
- The page link is `http://localhost:8080/` plus the path, with `#/settings` and without `?token=SECRET-QUERY-1`.
- The transcript excerpt holds what you said (the reference may be transcribed differently, guessed).
- Console errors list `showbug-test-error`. Failed requests list `/no-such-path` with status 404. The last clicks list the two buttons.
- `MASKTEST-1234`, `PRIVATE-TEXT-1` and `SECRET-QUERY-1` appear nowhere.
- `userId`, `accountId` and `plan` appear only if `identify` was called.
- The ticket context names the session id. Use it below as `SESSION_ID`.

S3. The key layout is `<PREFIX>/<PROJECT_ID>/SESSION_ID/...` while the routes are not on `TenantStorage`, and `<PREFIX>/<ORG_ID>/<PROJECT_ID>/SESSION_ID/...` after (`infra/aws/README.md`). The search covers both:

```sh
aws s3 ls s3://<BUCKET>/<PREFIX>/ --recursive | grep SESSION_ID     # media/000000.webm, 000001.webm, ..., events/000000.ndjson, ...
```

Recording and replay, using the key prefix the line above showed as `SESSION_KEYS`:

```sh
mkdir rec && cd rec
aws s3 cp s3://<BUCKET>/SESSION_KEYS/ . --recursive
cat $(ls media/*.webm | sort) > report.webm      # chunk names are zero-padded, so a plain sort orders them
cat events/*.ndjson | grep -c 'MASKTEST-1234'    # 0: input values are masked in the replay
cat events/*.ndjson | grep -c 'PRIVATE-TEXT-1'   # 0: [data-private] is blocked
cat events/*.ndjson | grep -c 'SECRET-QUERY-1'   # 1 or more is expected: the link's href keeps its query (known gap). The page URL is masked
```

`cat` of the chunks matches what the dev-only `stitched_media` in `routes/admin.py` does, which was run against local storage and not against S3 objects (UNVERIFIED). The first chunk carries the WebM header, so a missing first chunk leaves the rest unplayable (guessed). Play `report.webm`: the typed `MASKTEST-1234` and the `PRIVATE-TEXT-1` paragraph are visible in it. That is the documented limit; confirm the partner has read section 6. `grep -c` prints 0 and exits 1 when nothing matches.

Pass means every line above matched. Any mismatch: do not onboard. Delete the throwaway org (section 9) when done.

## 8. Key rotation

The public key is not a secret, so rotate on a schedule you choose or when you see sessions you did not expect.

```sh
cd apps/api    # with the production variables exported, as in section 3
uv run python -m app.cli rotate-key --project PROJECT_ID
# prints the new <PUBLIC_KEY>
```

1. Run the G1 check with the new key: 403 `origin_not_allowed`, not 401.
2. The partner deploys the snippet with the new key, then you run the section 7 test against their staging.
3. Check the old key is dead, with a wrong origin so the call creates nothing: `curl -s -w '\n%{http_code}\n' -X POST <API_ORIGIN>/api/v1/sessions -H 'Content-Type: application/json' -d '{}' -H 'X-Public-Key: OLD_KEY' -H 'Origin: https://example.invalid'`. 401 means revoked. 403 means the old key is still active.
4. UNCONFIRMED: whether `rotate-key` revokes the old key. The brief does not say. `project_keys` rows have `status` `active` or `revoked` and `revoked_at` (validator in `m0001_init.py`), and `docs/tenancy.md` says a revoked key stops working on the next request. If step 3 shows 403 and there is no revoke command, setting `status: "revoked"` on that row in `project_keys` with mongosh should do it. That path has not been run, and the code that reads `status` is not wired to the API yet. Re-run step 3.

Other credentials:
- `SECRETS_KEY` (seals each project's tracker secret): `python -m app.cli gen-key`; set the new value as `SECRETS_KEY` and the old one as `SECRETS_KEY_PREVIOUS`; restart the API; run `python -m app.cli reencrypt`; then remove `SECRETS_KEY_PREVIOUS` (`docs/tenancy.md`, "Sealed secrets"). Do this in the shell that runs the CLI and in the API's secrets.
- The AWS access key: `infra/aws/README.md`, "Create the access key".
- The OpenAI key and the Atlas user: `docs/setup-checklist.md`.

## 9. Offboard and delete data

1. Ask the partner to remove the script tag first. After deletion the old bundle still draws its button and fails on Start.
2. Hand over what they want. Tickets are already in their tracker. There is no export tool; recordings come out of S3 by hand (section 7).
3. Delete:

```sh
cd apps/api    # production variables exported, as in section 3
uv run python -m app.cli delete-org ORG_ID
```

The contract says `delete-org` removes the org's data. `docs/tenancy.md` says it only marks the org `deleting`, and a separate `purge` removes the rows and the S3 objects, rows in this order: `usage_counters`, `sessions`, `project_keys`, `invites`, `memberships`, `audit_events`, `projects`, then `orgs`. If `--help` lists `purge`, run it. Then verify:

```sh
uv run python -m app.cli verify      # exit 0
# the section 3 count snippet: every number 0
aws s3 ls s3://<BUCKET>/<PREFIX>/<ORG_ID>/ --recursive | wc -l        # 0
aws s3 ls s3://<BUCKET>/<PREFIX>/<PROJECT_ID>/ --recursive | wc -l    # 0. The current routes write under the project id, with no org segment
```

What deletion does not reach:
- The `users` row of the owner. Users are global and are not removed with an org (`docs/tenancy.md`).
- Old object versions and delete markers, if versioning is on (default off). The stack's lifecycle rule removes them after `NoncurrentVersionDays`.
- S3 lifecycle expiry is rounded up to midnight UTC and runs asynchronously. Atlas backups follow the cluster's own schedule.
- Sessions held on the API machine's disk (G1): SQLite `sessions.db` and local objects under `DATA_DIR`.
- Tickets already created in their tracker. Ask them to delete those.
- Whatever OpenAI retains under its own terms, and your logs.
- The partner's own tracker credentials. The sealed copy goes with the project row. They should revoke the key they gave you, or rotate the webhook secret.

## 10. Known limits of a pre-launch pilot

Platform
- Desktop Chrome only. Safari and Firefox are untested. Most mobile browsers have no `getDisplayMedia`.
- Single-page apps only. A full page load ends the session and loses the report in progress (`docs/multipage-investigation.md`). In-app navigation through soft-navigation libraries (Turbo, htmx boost, PJAX) is expected to work. A multi-page design exists only as a proposal.
- A session is at most 180 s and a project gets 30 sessions an hour today.

Data
- Raw tab video; no pixel redaction. No route exclusion. No regulated data.
- Console redaction is best effort and runs in the browser only. The SDK's own S3 uploads and the OpenAI handshake can appear in a ticket's network diagnostics, because only calls under `<API_ORIGIN>/api/v1` are filtered out.
- The consent text does not name OpenAI. There is no DPA, no subprocessor list and no per-project retention (the lifecycle rule is bucket-wide, default 30 days, a decision recorded in `docs/setup-checklist.md`).

Product
- No dashboard, no replay viewer, no review or approve step. Recordings only by hand from S3. The ticket's recording link is dead.
- The owner invite has no accept page. Nobody on the partner's side can log in.
- The sink for a CLI-created project is UNCONFIRMED (section 1). Origins cannot be edited after creation.
- Abandoned sessions get no ticket. The ticket queue lives in the API process; on start the worker re-queues ended sessions that are still `pending` from the database.
- `identify` ids are self-reported.
- The SDK files are unversioned and without integrity hashes. Every web deploy changes what the partner loads.

Operations
- One API instance, no tested restore, no uptime commitment. Until G1, sessions live on that instance's disk.

See also: `docs/tenancy.md`, `docs/tickets.md`, `docs/mvp-security-plan.md`, `docs/s3-storage.md`, `infra/aws/README.md`, `docs/setup-checklist.md`. `docs/deploy.md` is being written and was not in the checkout on 2026-10-25.
