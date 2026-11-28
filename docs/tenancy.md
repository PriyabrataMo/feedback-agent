# Tenant isolation

Showbug is a multi-tenant service: many customers (organisations) share one API, one MongoDB database
and one object-storage bucket, and each customer's recordings, tickets, credentials and people must be
invisible to every other customer, including when our own code has a bug. This document is the design
for that, the rules the code follows, and where each rule is enforced and tested.

Status words used below: **built** means the code exists and has tests in this repo; **planned** means
the design is settled here and the module is still to be written.

Contents: [Model](#the-model-in-one-page) · [Threats](#threat-model) · [Invariants](#invariants) ·
[Principals](#principals-and-scopes) · [Data](#data-model) · [Kernel rules](#kernel-rules) ·
[System doors](#system-doors-purpose-inventory) · [Storage](#storage-contract) ·
[SDK protocol](#sdk-protocol-data-plane) · [Dashboard API](#dashboard-api-control-plane) ·
[Credentials](#credentials-tokens-passwords-secrets) · [Quotas](#quotas-and-abuse-limits) ·
[Lifecycle](#tenant-lifecycle-and-deletion) · [Async rules](#async-and-non-blocking-rules) ·
[Operations](#operations-cli-configuration-start-up) · [Modules](#module-map) ·
[Proof](#what-the-proof-covers) · [Gaps](#known-gaps) · [Hooks](#later-hooks)

## The model in one page

**Pooled tenancy with a mandatory scope.** All tenants live in the same collections. Every row carries
`org_id` (and `project_id` where it belongs to one project). MongoDB has no row-level security, so the
guarantee is built in our own code, in layers that each assume the one above is wrong:

```
 request
   │  1. authenticate: a credential is verified BEFORE any tenant row is read
   ▼
 scope = OrgScope(org_id) | ProjectScope(org_id, project_id)     app/tenancy/*   (the only place scopes are minted)
   │  2. every query is built from a scope; the scope's ids are merged into the filter
   ▼
 guarded view = mongo.org(scope) | mongo.project(scope)          app/db/scoped.py + guards.py
   │  3. filters, updates and pipelines are checked against an allow-list; secrets stay hidden;
   │     every command carries a comment tag naming its scope; every read has a time limit
   ▼
 MongoDB  ($jsonSchema validators refuse rows without tenant ids, with malformed ids, or with a
           storage prefix that is not exactly {org}/{project}/{session})
```

Object storage follows the same shape: `TenantStorage` is built from a scope and refuses any key or
prefix outside it (`app/tenancy/storage.py`).

Three things are deliberately *not* tenant-scoped, and each is narrow and listed:

- **System doors** (`Mongo.system(purpose)`): jobs that start with no tenant, such as "which project owns
  this public key?" or "claim the next ticket job". Each is a registered purpose that grants exact
  collections and operations, and most must be addressed by exact key.
- **The identity door** (`Mongo.identity()`): `users`, `auth_tokens` and `device_codes` belong to people (or to a
  terminal's sign-in request), not tenants. Reachable only by keyed lookup.
- **The operator**: a person with shell access to the API host and the database URI, using the CLI.

Why pooled rather than a database per tenant: pilots are many and small, a shared schema means one
migration and one set of indexes, and cross-tenant jobs (the ticket queue, the sweeper, the operator
CLI) stay simple. The kernel resolves the database from the scope in one place, so a regulated customer
can later get their own database without touching callers (see [Later hooks](#later-hooks)).

## Threat model

We assume a signed-in user of tenant A, or someone holding a pilot's public key, is hostile, and that a
developer of ours will eventually write a bug. We do not assume the host, the database or the operator is
hostile.

| # | Threat | What it looks like | Defences |
|---|---|---|---|
| T1 | Cross-tenant id forgery (IDOR) | A's user sends B's org, project, session or storage key in a URL or body | Scope ids are merged into every query (I3). A foreign row answers exactly like a missing one (I4). Membership is proven before an `OrgScope` exists; `narrow()` checks a project belongs to the scope's org |
| T2 | Query injection | A JSON field that should be a string arrives as `{"$ne": null}`, `$where`, `$lookup` | Request models are strictly typed. The data layer allow-lists every operator and refuses server-side JavaScript, cross-collection stages and introspection anywhere in a query (`app/db/guards.py`). Ids must match `ID_PATTERN` |
| T3 | Scope confusion | Code forgets the scope, builds the wrong one, or reaches a collection directly | No unscoped access exists (I1). Scopes are minted only under `app/tenancy/` (I2). A wire-level spy proves each command names its own scope; architecture tests scan the source |
| T4 | Storage traversal and prefix collision | `../`, a stray slash, a foreign key, or listing `org_1` also returning `org_10` | Keys must match one exact shape and name the caller's own org and project. Prefixes always end in `/`. Anything a provider returns from outside the prefix is dropped |
| T5 | Credential theft, replay, key abuse | Leaked database; a pilot's public key copied from their page and used elsewhere | Tokens are 256-bit random and stored as SHA-256 only. Passwords are scrypt. Sink secrets are sealed (Fernet). A public key proves nothing alone: it needs an allowed Origin, quotas, a per-session token and can be revoked at once |
| T6 | Resource exhaustion and cost | Unbounded sessions, uploads, scrypt CPU, giant filters | Per-project quotas, body and sequence caps, a hasher concurrency gate that sheds load, `MAX_LIMIT` on lists, a 5 s server-side limit on reads, pipeline and list-operand caps |
| T7 | Privilege escalation inside a tenant | A viewer acts as admin; an admin lifts the operator's suspension; the last owner removed; an invite replayed | Role matrix checked on every org route. `orgs.status` is system-only. Last-owner rule inside a transaction. Invites are consumed by one atomic update and their fields are immutable |
| T8 | Lifecycle and error leaks | Deleted tenant data lingers; error text or logs echo tenant data or secrets | Deletion is ordered, complete and verified. Errors are `{"error": code}` only. Secret fields are hidden on every read. Logs never carry tokens, keys or request bodies |

**Out of scope** (stated so nobody assumes otherwise): a compromised API host or its environment; a
malicious operator with database access; network-level denial of service (the edge handles that);
cross-site scripting on a customer's own site (it can read that page's public key and its in-memory
session token, never another tenant's); compromise of the SDK supply chain; per-tenant encryption keys
(a later hook).

## Invariants

These are the properties the design stands on. Each names where it is enforced and what proves it.

| # | Invariant | Enforced in | Proven by |
|---|---|---|---|
| I1 | No code path reaches tenant rows without a scope, an identity door or a registered purpose | `app/db/scoped.py`, `system_access.py`; no collection handle leaves `app/db` | `tests/test_db_scoped.py`, `test_db_guards.py`; `test_architecture.py` (planned): pymongo is imported only under `app/db` |
| I2 | A scope can only narrow, and is minted only under `app/tenancy/`, only after a credential is verified | `app/tenancy/scope.py` | `tests/test_tenancy_scope.py`; `test_architecture.py` (planned): scope constructors and doors appear only under `app/tenancy/` |
| I3 | Every query carries the scope's ids; callers cannot name or change tenant fields | `app/db/scoped.py` scope merge, `guards.py` | `test_db_scoped.py` (two-tenant isolation per operation, attacker-supplied scope fields rejected, Hypothesis oracle) |
| I4 | A row of another tenant is indistinguishable from a missing row | `NotFound` in `app/tenancy/errors.py`, `narrow()` | `test_tenancy_scope.py`; `test_tenancy_kernel.py`, `test_poc_two_tenants.py` (planned): attack matrix |
| I5 | Credentials are verified before a scope exists, and stored only as hashes or sealed values | `tokens.py`, `passwords.py`, `secretbox.py` | `test_tenancy_primitives.py`, `test_tenancy_passwords.py`, `test_tenancy_secretbox.py` |
| I6 | An object key cannot leave its scope | `app/tenancy/storage.py` | `tests/test_tenancy_storage.py` |
| I7 | Secrets are write-only: no read returns one, no filter can probe one, no sort can leak one | `secret_fields` in `specs.py`, `guards.py` | `test_db_guards.py`, `test_db_scoped.py` |
| I8 | The database refuses malformed tenant rows whatever code wrote them | `$jsonSchema` validators in `app/db/migrations/m0001_init.py` | `tests/test_db_migrations.py` |
| I9 | Deleting an org removes its rows and objects, in an order that never strands a child, and removes nothing of anyone else's | `OrgDb.purge_all`, `TenantStorage.purge`, `app/tenancy/lifecycle.py` (planned) | `test_db_scoped.py` (purge isolation); `test_lifecycle.py` (planned) |
| I10 | Deleting a project removes its rows and objects, children first, and nothing of another project's or tenant's; its audit events stay, and the row of a project an operator restored meanwhile is never removed | `ProjectDb.purge_all`, `TenantStorage.purge`, `app/tenancy/project_deletion.py` | `test_project_deletion.py` |

Two properties are checked at the wire rather than in behaviour, because a behavioural test cannot see
them: every CRUD command sent to MongoDB carries a `comment` tag naming its scope, and every command a
view sends inside a transaction really joins that transaction (`tests/mongo_spy.py`,
`test_db_scoped.py`).

## Principals and scopes

| Principal | Credential | Verified by | Scope minted | Module |
|---|---|---|---|---|
| Browser SDK, no session yet | `X-Public-Key: pk_…` and the `Origin` header | key row → project (active) → org (active) → Origin in the project's `allowed_origins` | `ProjectScope` | `app/tenancy/sdk_auth.py` (planned) |
| Browser SDK, in a session | the above plus `X-Session-Token: sst_…` | session row matched by `{_id, session_token_hash}` inside that project; not expired | `ProjectScope` and the session row | `app/tenancy/sdk_auth.py` (planned) |
| Dashboard user | `Authorization: Bearer dbt_…` | token hash → `auth_tokens` (unexpired) → user (active); org id from the URL → membership → org status | `OrgScope` and a role, then `narrow()` for project routes | `app/tenancy/dashboard_auth.py` (planned) |
| Invitee | `ivt_…` in the request body | hash → pending, unexpired invite, consumed atomically | none until accepting creates a membership | `app/tenancy/invites.py` (planned) |
| Terminal signing in (the CLI's browser login) | the `deviceCode` in the request body of `POST /api/v1/device/token` | hash → `device_codes` row: approved by a person, unexpired, collected once (the claim is a conditional update) | none: it only receives the API token that an owner or admin made for their organisation when they approved | `app/tenancy/device_login.py` |
| Ticket worker | none: an internal job | claims a session row that needs a ticket | `ProjectScope` taken from the claimed row | `app/tenancy/jobs.py` (planned) |
| Sweeper and purge | none: internal jobs | read rows through their own purposes | scopes taken from the rows | `app/tenancy/jobs.py`, `lifecycle.py` (planned) |
| Operator | shell access to the host and `MONGODB_URI` | there is no HTTP surface | system doors, through the CLI | `app/cli.py` calls `app/tenancy/*` (planned) |
| Anyone | nothing | n/a | none | only `/healthz`, `POST /api/v1/auth/login`, `POST /api/v1/invites/accept` and CORS preflight |

```
SDK request                                    Dashboard request                          Worker
  X-Public-Key + Origin                          Authorization: Bearer dbt_…                (timer)
        │ shape check, no I/O                          │ shape check, no I/O                   │
        ▼                                              ▼                                       ▼
  sdk_key_lookup ─► project, org status          auth_tokens ─► user                      worker_claim ─► session row
        │ Origin ∈ allowed_origins                     │ org id from path                      │ ProjectScope.of_row(row)
        ▼                                              ▼                                       ▼
  ProjectScope ─► (+ session token) ─► handler   membership_check ─► role ─► OrgScope ─► handler     scoped views only
```

Rules for the dashboard: the organisation always comes from the URL path and is proven by a membership
(never read from a body, header or token); a caller who is not a member gets `404 not_found`, a member
whose role is too low gets `403 forbidden`; an org that is `deleting` answers `404` to everyone; an org
that is `suspended` answers `403 org_suspended` to every call except reads. Roles, most to least: owner,
admin, member, viewer.

## Data model

Every collection is declared in `app/db/specs.py` and cannot be used until it is. Kinds: **ORG** rows carry
`org_id`; **PROJECT** rows carry `org_id` and `project_id` (an `OrgScope` may read and update them across
its projects, only a `ProjectScope` may create them); **IDENTITY** rows belong to no tenant and are
reachable only by keyed lookup.

| Collection | Kind | Notes |
|---|---|---|
| `orgs` | self | `_id` is the org id. `status` (`active`, `suspended`, `deleting`) and `deleting_at` are changed only by the operator or the kernel's lifecycle calls. Unique `slug` |
| `users` | identity | Global. `email_lc` unique; lookups by `_id` or `email_lc` only. `password_hash` is secret. `failed_logins`, `locked_until` drive lockout |
| `auth_tokens` | identity | `_id` is the SHA-256 of a `dbt_` token. TTL index on `expires_at` removes expired rows. Lookups by `_id` or `user_id` only |
| `device_codes` | identity | A terminal's request to sign in through a browser (the CLI's `login`). `_id` is the SHA-256 of the long device code only the terminal knows; `user_code_hash` (unique, secret) is the hash of the short code a person types. Lookups by those two keys only. `status` is `pending`, `approved`, `denied` or `consumed`. From approval until the terminal collects it the new API token waits in `token_enc` (sealed, secret); collecting unsets it, so the row never holds a token in plain text and answers once. Ten-minute life; TTL index on `expires_at` removes the row an hour later |
| `memberships` | org | Unique `(org_id, user_id)`. `role` is `owner`, `admin`, `member` or `viewer`. `user_id` never changes |
| `invites` | org | `token_hash` unique and secret. `email_lc`, `role`, `expires_at` never change. `status` is `pending`, `accepted` or `revoked` |
| `projects` | org | Unique `(org_id, slug)`. `allowed_origins` (≤ 50), `review_required`, `limits`, `sink` with the sealed `sink.secret_enc` (secret). Partial index on `allowed_origins` for active projects, used by CORS preflight. `status` is `active`, `suspended` (paused by an admin) or `deleting` (its owner deleted it: `deleting_at` says when, `status_before` what it was; a partial index `deleting_due` on `deleting_at` finds the ones due for purging) |
| `project_keys` | project | `public_key` unique and immutable. `status` is `active` or `revoked` |
| `sessions` | project | A recording. `prefix` must equal `{org_id}/{project_id}/{_id}` (the database checks this). `session_token_hash` is secret. `status` is `active`, `ended`, `abandoned` or `cancelled`. Carries the transcript, context, usage and ticket fields |
| `usage_counters` | project | One row per `(kind, bucket, subject)`; its `_id` is `{project_id}:{kind}:{bucket}:{subject}`, so an upsert on the id is race-free. TTL index on `expires_at` |
| `audit_events` | org, project-aware | Append-only: no update, no delete (the org purge is the only remover) |
| `schema_migrations` | internal | Owned by `app/db/migrate.py` |

Ids are `<prefix>_<16 hex>` (`org_`, `prj_`, `usr_`, `ses_`, `mem_`, `inv_`, `key_`, `aud_`) and always match
`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`: no slash, dot, dollar or space, which is what makes an id safe both as
a query value and as a storage path segment. The `usage_counters` `_id` is the one exception (it joins four
parts with colons) and is validated separately.

Audit events record who did what to which org: `actor` is `{type: user|operator|system|sdk, id}`, `action` is
dotted lowercase (`project.create`, `member.role_change`, `key.revoke`), and `meta` holds ids and role
names only, never a secret, token or free text from an end user.

## Kernel rules

The data layer (`app/db/`) is the only code that talks to MongoDB. It is async (PyMongo's native
`AsyncMongoClient`), and these are its rules, each covered by tests:

1. A view is built from a scope (`mongo.org(scope)`, `mongo.project(scope)`), the identity door
   (`mongo.identity()`) or a registered purpose (`mongo.system(name)`). There is no fourth way.
2. A scoped read or write merges the scope's ids into the filter. A caller never names `org_id` or
   `project_id`; naming one is an error, so a mistake is loud instead of an empty result. An insert has
   the scope's ids stamped on it, and `project_id` is only ever set by a `ProjectScope`.
3. An update cannot change `_id`, `org_id`, `project_id`, a field the collection marks immutable, or
   (outside a system door) a `system_only` field such as `orgs.status`.
4. Filters, updates and pipelines are checked against an allow-list. Server-side JavaScript,
   cross-collection stages, introspection and `$expr` are refused wherever they appear. Depth, node count,
   pipeline length and list operands are capped.
5. Secret fields are hidden on every read unless named in `reveal=`. A filter may match one only by an
   exact, non-empty string (that is how a token hash is looked up); a secret cannot be sorted on, ranged,
   matched by pattern, or reached through a parent or child path.
6. Every CRUD command carries a `comment` naming its scope: `t={org}/{project}`, `t={org}`, `sys:{purpose}`,
   `idn`, `int`. That tag is how an operator finds a tenant's queries in the profiler and the server log.
7. Every read has a server-side time limit of 5 s (`maxTimeMS`) and every list has a `limit` of at most 1000.
8. Identity rows are reachable only by exact-string keyed lookup on the keys the collection declares,
   never by scan.
9. System doors are keyed unless scanning is the job's whole point; a system write needs a non-empty
   filter; an unknown purpose, or an operation outside the grant, is a `TenancyViolation`.
10. The `orgs` view is addressed with `{}`: the scope is the filter, so there is no id to forge.
11. A transaction is `Mongo.transaction(fn)`. Views taken from the `Tx` it passes join it. The callback
    may run again after a transient error, so it must be idempotent and must do no non-database work.
12. An upsert that loses a race on its unique key is retried once outside a transaction; a second loss is
    reported as `DuplicateKey`, which quotas read as "limit reached".
13. Request ids are validated with `is_id` before they are used, and a malformed id is a `404`, not a
    `422`, so the shape of an id is not an oracle either.

Errors from the data layer (`DbError` and subclasses: `TenancyViolation`, `DuplicateKey`,
`SchemaViolation`, `Unavailable`) mean a bug or an outage and end as a `500` that someone investigates.
Normal answers are `DomainError`s (`app/tenancy/errors.py`) and become `{"error": code}`.

## System doors (purpose inventory)

This table is read by `tests/test_architecture.py` (planned). It fails if a purpose is registered in
`app/db/system_access.py` without a row here, if a row's grants differ from the registered grants, if code
opens a purpose that is not registered, or if a module not listed in **Opened from** opens it. Grants are
written `collection.operation(keys)`: the keys are fields the filter must match by exact string, and `*`
means the operation scans by design.

| Purpose | Grants | Opened from | Why |
|---|---|---|---|
| `cors_preflight` | `projects.find_one(allowed_origins)` | `app/tenancy/sdk_auth.py` | A browser preflight carries no project key, so the only question is whether any project allows this Origin |
| `sdk_key_lookup` | `project_keys.find_one(public_key)`, `project_keys.update_one(public_key)`, `projects.find_one(_id,org_id)`, `orgs.find_one(_id)` | `app/tenancy/sdk_auth.py` | Resolve the public key on an SDK request to its project and check the org is active. The project is looked up by the key row's own org and project ids, so a key resolves only to the project it was issued for. A started session stamps the key's last use |
| `membership_check` | `memberships.find_one(org_id,user_id)`, `orgs.find_one(_id)` | `app/tenancy/dashboard_auth.py` | Prove a dashboard user belongs to the org named in the URL before an `OrgScope` exists |
| `share_lookup` | `share_links.find_one(token_hash)` | `app/tenancy/shares.py` | Resolve a share-link secret, by its hash, to the one session it was made for before any scope exists. The scope is then built from that row and the session is read through it, only while the link is unexpired and not revoked |
| `my_memberships` | `memberships.find(user_id)`, `orgs.find_one(_id)` | `app/tenancy/dashboard_auth.py` | List the orgs the signed-in user belongs to, keyed by the verified user id |
| `invite_lookup` | `invites.find_one(token_hash)`, `invites.find_one_and_update(token_hash)` | `app/tenancy/invites.py` | Find and atomically consume an invite by its token hash; the invitee has no org yet |
| `provision_org` | `orgs.insert_one(*)` | `app/tenancy/orgs.py` | Create a tenant; there is no scope until the org row exists |
| `operator_orgs` | `orgs.find(*)`, `orgs.find_one(*)`, `orgs.count(*)`, `orgs.update_one(_id)` | `app/tenancy/orgs.py` | Operator: list and look up organisations across tenants, and suspend, resume or start deleting one. `orgs.status` is the operator's alone |
| `worker_claim` | `sessions.find(*)`, `sessions.find_one_and_update(*)`, `sessions.update_many(*)` | `app/tenancy/jobs.py` | Ticket worker: claim the next session that needs a ticket, then work under its own scope |
| `email_queue` | `email_jobs.find_one_and_update(*)`, `email_jobs.update_many(*)`, `email_jobs.count(*)`, `email_jobs.find_one(*)` | `app/integrations/queue.py` | Mail worker: claim the next due email job (or one whose lease expired), release leases on shutdown, and report queue depth. The job then runs under its own org's scope (`email_jobs.token_enc`, the sealed accept link, is hidden from every read but the worker's) |
| `job_queue` | `jobs.find_one_and_update(*)`, `jobs.update_many(*)`, `jobs.count(*)`, `jobs.find_one(*)` | `app/integrations/queue.py` | Worker: claim the next due job (finalise a recording, expire old sessions, purge a deleted org) or one whose lease expired, release leases on shutdown, and report queue depth. The job then runs under its own org's scope |
| `session_sweeper` | `sessions.find(*)`, `sessions.update_many(*)`, `jobs.insert_one(*)` | `app/tenancy/lifecycle.py` | Mark sessions that never ended as abandoned once their deadline plus grace has passed, and queue the job that finalises their recording |
| `session_budget` | `sessions.count(*)` | `app/tenancy/recordings.py` | Count the sessions started in the last day across every tenant, so the platform's daily ceiling on realtime spend holds whichever organisation asks for the next session |
| `purge_discovery` | `orgs.find(*)`, `projects.find(*)`, `jobs.insert_one(*)` | `app/tenancy/lifecycle.py`, `app/tenancy/project_deletion.py` | Find what the lifecycle jobs are for: the organisations and projects marked deleting (to purge their data) and the active organisations (to expire their old sessions), and queue each its job |
| `operator_projects` | `projects.find_one(_id,org_id)`, `projects.update_one(_id,org_id)` | `app/tenancy/project_deletion.py` | Operator CLI `restore-project`: look up one project by its own ids and bring back one that is waiting to be purged |
| `integrity_scan` | `orgs.find(*)`, `projects.find(*)`, `project_keys.find(*)`, `sessions.find(*)`, `memberships.find(*)`, `invites.find(*)`, `usage_counters.find(*)`, `audit_events.find(*)` | `app/tenancy/integrity.py` | Operator `verify`: read-only sweep for orphaned rows and mismatched tenant references |

The identity door (`Mongo.identity()`, `users`, `auth_tokens` and `device_codes` by keyed lookup only) may be opened only
from `app/tenancy/accounts.py`, `app/tenancy/dashboard_auth.py` and, for the sign-in of machines,
`app/tenancy/device_login.py`. The CLI and the routes never open a
door or construct a scope: they call functions in `app/tenancy/` and use the scopes those return.

## Storage contract

Every object lives at `<org>/<project>/<session>/media/<seq>.<webm|mp4>` or
`<org>/<project>/<session>/events/<seq>.ndjson`, with a six-digit zero-padded `seq`. `TenantStorage` is
built from a scope and checks every key and prefix against it before the provider sees it:

- A key that is not exactly this shape, or that names another org or project, raises `TenancyViolation`.
  Keys are built by the server from validated ids, so a failure here is a bug, not an answer.
- A project scope cannot list or purge its whole org; an org scope cannot build object keys.
- A prefix always ends in `/` before it reaches the provider. Without that, listing `org_1` on a store with
  plain string-prefix matching (S3) also returns `org_10/…`, which belongs to another tenant.
- `list` drops any key the provider returns from outside the prefix. `purge` removes whatever is under the
  prefix even if a key has an odd shape, because a leftover object is exactly what a purge exists to find.
- User input that reaches a key is validated first and answers with an ordinary `400`: the sequence number
  (`bad_seq`, 0 to 999 999 in storage; the route accepts 0 to 100 000, which is stricter) and the file type.
  The client's content type is never signed into an upload URL; the server picks it from the extension.
- Presigned upload URLs last 300 s; the local development backend signs with `DEV_STORAGE_SECRET`
  (HMAC over key and expiry) and refuses a key that is not a tenant object key.

## SDK protocol (data plane)

The SDK runs in a pilot's web page, so everything here is reachable by anyone who can read that page.
Wire shapes stay as the SDK already sends them (`packages/sdk/src/types.ts`) except where this section
says otherwise; the final shapes are written up in `docs/sdk-api.md` (planned).

| Call | Credentials | Success |
|---|---|---|
| `GET /api/v1/config` | `X-Public-Key`, `Origin` | `200` `{enabled, maxSessionSeconds}`; lets the SDK decide whether to show itself without using quota |
| `POST /api/v1/sessions` | `X-Public-Key`, `Origin` | `201` `{sessionId, sessionToken, maxSessionSeconds, realtime}`; the token (`sst_…`) is shown once, and the SDK keeps it in memory only |
| `POST /api/v1/sessions/{id}/upload-url` | key, `Origin`, `X-Session-Token` | signed upload URL for `media/{seq}` |
| `POST /api/v1/sessions/{id}/events` | key, `Origin`, `X-Session-Token` | stores one NDJSON segment (body ≤ 1 MB) |
| `POST /api/v1/sessions/{id}/end` | key, `Origin`, `X-Session-Token` | stores the transcript, sanitised context and usage; queues the ticket. **Idempotent**: a second call answers the same and queues nothing |
| `POST /api/v1/sessions/{id}/cancel` | key, `Origin`, `X-Session-Token` | deletes the recording's content and keeps a tombstone row (id, timestamps, usage) so quota and audit stay true |
| `OPTIONS` anything | none | allowed iff some active project lists this Origin |
| `PUT/GET /api/v1/storage/{key}` | signed URL | local development backend only |

Rules:

- A session id in the path is never trusted alone. The session is found with `{_id, session_token_hash}`
  inside the project the key resolved to, so a wrong token, another project's session and a missing
  session all answer `404 not_found`.
- The `Origin` header is a browser control, not authentication: a script can set any value. What it stops
  is another website's visitors using a pilot's key from their own browsers. What contains abuse by
  scripts is the quotas, the per-session token, the kill switch (revoking a key or suspending a project
  takes effect on the next request) and, later, a signed launch grant on `POST /sessions` (see hooks).
- CORS: `Access-Control-Allow-Origin` echoes the request's Origin only when it is allowed;
  `Access-Control-Allow-Headers: Content-Type, X-Public-Key, X-Session-Token`; `Vary: Origin`;
  `Access-Control-Expose-Headers: Retry-After`.
- A failed realtime-provider call must leave no session row and no quota charge, and answers
  `502 realtime_unavailable`.
- Dashboard routes send no CORS headers at all. The browser reaches them only through the dashboard's own
  server (see below), so no other website's script can call them from a signed-in browser.

| Error | Status | Meaning |
|---|---|---|
| `invalid_key` | 401 | missing, malformed, unknown or revoked public key |
| `origin_not_allowed` | 403 | missing or unlisted Origin |
| `project_disabled` | 403 | project or org suspended or deleting |
| `rate_limited` | 429 | quota reached; carries `Retry-After` |
| `session_expired` | 410 | past its deadline plus grace |
| `not_found` | 404 | missing, foreign, or wrong token: never told apart |
| `bad_seq`, `bad_json`, `bad_request` | 400 | malformed input |
| `too_large` | 413 | body over the limit |
| `realtime_unavailable` | 502 | the model provider could not be reached |

## Dashboard API (control plane)

Dashboards are used by customers' staff, and reached only through a Next.js server that keeps the token
in an httpOnly cookie and forwards `Authorization: Bearer dbt_…`. The API holds no browser cookies, so it
has no cross-site request forgery surface of its own; the dashboard server protects its cookie
(SameSite=Lax; writes go through Server Actions, which check the Origin).

**Revised 2026-11-28.** Sign-in is Google (`docs/google-oauth.md`) and signup is self-serve: anyone with a
Google account may create an organisation. This replaces the password login and the operator-only signup
described in earlier versions of this section. The table lists what is mounted today
(`app/routes/dashboard.py`, `app/routes/org_sessions.py`). A non-member gets `404`, a member below the
role gets `403`.

| Route | Role | Notes |
|---|---|---|
| `POST /api/v1/auth/google` | none | `{id_token, nonce}` → `{token, user}`. The API verifies the ID token itself: signature (Google's JWKS), issuer, audience = `GOOGLE_CLIENT_ID`, expiry, `email_verified`, nonce. Users are keyed by Google's `sub` |
| `POST /api/v1/auth/dev` | none | `{email, name?}`; development only, `404` when `APP_ENV=production` |
| `POST /api/v1/auth/logout` | any | deletes this token's row |
| `GET /api/v1/me` | any | the user and the orgs they belong to, with role and status |
| `POST /api/v1/orgs` | any | `{name}`; the caller becomes owner. At most 20 organisations per user (`MAX_ORGS_PER_USER`) |
| `GET /api/v1/orgs/{org}` | viewer | |
| `PATCH /api/v1/orgs/{org}` | admin | rename |
| `GET /api/v1/orgs/{org}/members` | viewer | |
| `PATCH …/members/{user}` | admin | only an owner may grant or change `owner`; the last owner cannot be demoted (checked in a transaction) |
| `DELETE …/members/{user}` | admin, or self | a member may leave; the last owner cannot |
| `GET/POST /api/v1/orgs/{org}/invites`, `DELETE …/invites/{id}` | admin | the link is emailed (the request only queues the email, in the invite's transaction: `app/mail`, `docs/deploy.md` "Email") and also returned once, on creation. Each invite lists its `emailStatus` (`queued`, `sent`, `failed`); accepted ones stay listed for a week |
| `POST …/invites/{id}/resend` | admin | a new invite for the same address and role, and so a new link and email; the old link stops working. At most one email per address a minute and five an hour, 50 an hour per org (`429 rate_limited`) |
| `GET /api/v1/invites/{token}` | none | preview: organisation name, invited address, role, expiry |
| `POST /api/v1/invites/{token}/accept` | any | the signed-in address must equal the invited one (`invite_email_mismatch`) |
| `GET /api/v1/orgs/{org}/audit` | admin | newest first, 100 |
| `GET /api/v1/orgs/{org}/projects` | viewer | |
| `POST /api/v1/orgs/{org}/projects` | admin | creates the project and its first public key |
| `GET …/projects/{project}` | viewer | |
| `PATCH …/projects/{project}` | admin | name, allowed origins, status (pause), limits within the platform ceilings |
| `DELETE …/projects/{project}` | owner, signed in (no API token) | the body `{"confirm": "<the project's slug>"}`; `202 {status: "deleting", purgeAfter}`; a second call is `404`. See "Tenant lifecycle and deletion" |
| `GET/POST …/projects/{project}/keys`, `DELETE …/keys/{key}` | viewer to list, admin to change | revocation reaches the data plane within 30 s (key cache) |
| `GET /api/v1/orgs/{org}/sessions[?project=]` and `/{id}` | viewer | |
| `GET …/sessions/{id}/events`, `…/media` | viewer | replay data, streamed (events a segment at a time; media from the stored chunks one byte range at a time); media supports `Range` |
| `DELETE …/sessions/{id}` | admin, signed in (no API token) | erases one session, see "Tenant lifecycle and deletion"; `204`, a second call is `404` |

Dashboard-only routes, outside the machine API's document (signed-in people, never an API token):
`GET` and `PUT …/retention` (admin; the org's retention in days, `{"days": null}` for the platform's default) and
`DELETE /api/v1/orgs/{org}` (owner; the body `{"confirm": "<the org's slug>"}`; `202`), see "Tenant lifecycle and
deletion". `GET …/sessions/{id}/media` and `…/events` take `?redirect=true` (see "Recordings after the session").

Not built yet: a screen for the two routes above; the per-project ticket sink
(`PUT …/sink`); the ticket review queue. Session rows of the built-in dev project still live in SQLite behind a
bridge (`docs/platform-plan.md`, section 4).

Every write on this table adds an audit event. The legacy development routes under `/api/v1/admin` expose
every session of every project without authentication; they are removed, not guarded, when these routes
exist.

Route inventory (planned, `test_architecture.py`): every route the app mounts is classified as public
(listed above), SDK-authenticated, or dashboard-authenticated, and a new route that is none of these
fails the test.

## Credentials: tokens, passwords, secrets

**Bearer tokens** (`app/tenancy/tokens.py`, built). `<kind>_<43 URL-safe characters>`: 256 random bits. Kinds:
`dbt` dashboard, `sst` session, `ivt` invite. Only the SHA-256 is stored, and it is the lookup key, so
verifying a token is one indexed read with no timing difference to exploit. A fast hash is right here
because the secret is already random; there is nothing to brute-force. The shape is checked before any
hashing or query, so garbage and oversized input are turned away without touching the database. The public
key (`pk_…`) is stored as is, because it is meant to be pasted into a page and proves nothing alone.

Lifetimes: dashboard token 7 days; invite 7 days; session token until its session's deadline plus 60 s.

**Passwords** (`app/tenancy/passwords.py`, built but unused since sign-in moved to Google on 2026-11-28). scrypt with N=2^15, r=8, p=3 (about 32 MiB and a
fraction of a second), a 16-byte random salt, stored as
`scrypt$N$r$p$salt$digest`. Policy: 10 to 128 characters, no NUL; input over 1024 characters is refused
before any work. Verification runs in a worker thread behind a concurrency gate (4 at once, 64 waiting);
beyond that it answers `429 busy` instead of queueing without bound. An unknown user or a corrupt stored
hash is verified against a cached dummy hash, so the response time does not reveal which. Stored parameters
are bounds-checked before use (a tampered hash cannot ask for gigabytes), and `needs_rehash` lets a login
upgrade an old hash. Lockout: after 5 consecutive failures the account is locked for 15 minutes
(`users.failed_logins`, `users.locked_until`); a success resets the count. The caller still sees only
`401 invalid_credentials`.

**Sealed secrets** (`app/tenancy/secretbox.py`, built). A project's ticket-tracker key is sealed with Fernet
(`v1:` prefix). The sealed payload binds its context (`{org}/{project}/sink`), so a sealed value copied
into another project's row fails to open. `SECRETS_KEY` is the current key and `SECRETS_KEY_PREVIOUS` an
older one that is still accepted, so a key can be rotated: add the new key, run `python -m app.cli
reencrypt`, then drop the old one. The application reads a secret only at the moment it calls the tracker.

## Quotas and abuse limits

A public key can be copied out of a page, so each project has hard limits, kept in `projects.limits` within
platform ceilings the dashboard cannot exceed:

| Limit | Default | Counter (`usage_counters.kind`, `bucket`, `subject`) |
|---|---|---|
| Sessions per hour | 30 | `session_hour`, `YYYYMMDDHH`, `` |
| Sessions per month | 1000 | `session_month`, `YYYYMM`, `` |
| Sessions per client address per hour | 10 | `ip_hour`, `YYYYMMDDHH`, hash of the address |
| Session length | 180 s | `deadline_at` on the session, and the realtime call's hang-up (below) |

Two ceilings sit above the projects, because one account can own many organisations and many projects. They
count the sessions started in the last 24 hours, are read before a session is created (a few starts racing
for the last place may overshoot by about as many) and answer `429 org_daily_limit` and `503 capacity`:

| Ceiling | Default | Setting |
|---|---|---|
| Sessions one organisation may start | 200 | `ORG_DAILY_SESSIONS` |
| Sessions the whole platform may start: the spend ceiling for realtime AI | 500 | `PLATFORM_DAILY_SESSIONS` |

Neither can be raised from a page or the dashboard, and 0 closes the gate. A session is capped at its
project's length (600 s at most), so the platform ceiling bounds a day's realtime spend at that many sessions
of that length. Each environment counts its own database, so the three environments together may spend three
times the ceiling. The platform count is the `session_budget` purpose, helped by an index on
`sessions.started_at` (migration 0005; without it the count is a scan, still correct).

Checks run in this order: the project's hourly and monthly counts, the organisation's day, the platform's
day, and last the client address, so a refusal never uses up one of the address's slots. The built-in dev
project (no organisation) is exempt from the last three.

**The realtime call.** Audio goes straight between the browser and the model provider, so the API cannot cut
it by closing a request. Instead the API opens the call: the SDK posts its WebRTC offer to
`POST /sessions/{id}/realtime`, the API makes the provider requests with its own credentials (nothing reaches
the browser), allows one call per session, and keeps the call id (a call whose id the provider does not give is refused, not handed over). `app/realtime/calls.py` hangs the call up
at the session's deadline plus 15 s (an honest page ends it first), at once on `/end`, and at shutdown. The
timers live in the API process: a call still open across a crash is bounded only by the provider's own limit.

A counter is claimed with one conditional upsert: `update_one({"_id": id, "count": {"$lt": limit}},
{"$inc": {"count": 1}, "$setOnInsert": …}, upsert=True)`. If the row exists and is at its limit the filter
does not match, the upsert tries to insert the same `_id`, and the duplicate-key error means "limit
reached". Two requests racing for the last slot cannot both win. Counters expire through a TTL index.
The client address is what uvicorn reports (`--proxy-headers`, trusted from `FORWARDED_ALLOW_IPS`): behind
Caddy that is the `X-Forwarded-For` Caddy sets, replacing any a client sent, and port 8000 is not published.
An IPv6 address counts as its /64. In development this machine is exempt, as everyone is on it. Only a salted
hash of the address is stored, and the TTL index drops it after two hours.

Other caps: event bodies 1 MB; transcript, console, network and click lists are clipped on `/end`; list
queries 1000 rows; request bodies are read with a hard byte limit before parsing.

## Tenant lifecycle and deletion

An org is `active`, `suspended` or `deleting`.

- **Suspend** (operator): SDK calls answer `403 project_disabled`; the dashboard is read-only. **Resume**
  reverses it. Only the operator can do either, because `orgs.status` is system-only.
- **Delete** (owner from the dashboard, or operator): mark the org `deleting` first, which blocks SDK ingest
  and hides the org (`404`), then purge, then verify. The purge removes the org's objects by prefix, then its
  rows in dependency order (`usage_counters`, `sessions`, `project_keys`, `invites`, `memberships`,
  `audit_events`, `projects`) with the `orgs` row last, so an interrupted purge leaves an org that is still
  marked `deleting` and is found again. `OrgDb.purge_all` refuses to run unless the org is `deleting`. Users
  are global and are not deleted with an org; a user with no memberships left simply has no access.
- **Verify** (`python -m app.cli verify`): a read-only sweep through `integrity_scan` for orphaned rows,
  rows whose project belongs to another org, and sessions whose prefix does not match their ids.
- Project deletion is the same sequence one level down (see "Deleting a project" below).
- **Delete one session** (`DELETE /api/v1/orgs/{org}/sessions/{id}`, a signed-in admin or owner; no scope exists
  for it, so an API token gets `403 session_required`). The session's objects go first
  (`TenantStorage.purge` of `<org>/<project>/<session>/`, in `DeleteObjects` batches of 1,000), then one
  transaction deletes its `deliveries` rows and the session row and writes the audit event `session.deleted`
  (target the session id; meta its status and how many objects were removed; never transcript text). If storage
  fails the answer is `502 storage_unavailable` and nothing else has changed; if the database fails the objects
  are already gone and the retry finds none left, so the same request is always safe to send again. An `active`
  session may be deleted (abandoned ones stay active). Tickets already created in Linear or GitHub, and webhooks
  already sent, are not touched. A chunk the page was still uploading with an unexpired URL can land after the
  purge (at most 5 minutes later); the session no longer exists to link it, and the bucket's lifecycle rule
  removes it.

### Retention, abandoned sessions and deleting an org: the worker's jobs

Everything below is done by the worker (`python -m app.worker`), through the `jobs` queue (`app/tenancy/jobs.py`: a
lease, backoff and a dead state like deliveries and email). Each worker runs a `Scheduler` every five minutes
(`app/tenancy/lifecycle.py`). It does not do the work, it asks for it: a row with a unique `key`, so any number of
workers ask and the work is queued once. These jobs delete data, so `LIFECYCLE=off` stops them without a deploy:
the scheduler asks for nothing, and an `expire` or `purge_org` job that was already queued fails with "lifecycle jobs
are switched off" and is tried again when the switch is back on. Finalising a recording is not one of them.

- **Abandoned sessions.** An `active` session whose deadline plus one hour has passed (the hour `/end` is still
  accepted, `routes/sdk.py` `END_GRACE`) is marked `abandoned`, its `ended_at` set to its deadline, and its
  `finalize` job queued, in one transaction.
- **Retention.** An organisation keeps its sessions for `orgs.retention_days` (7 to 365; unset means the platform's
  `RETENTION_DAYS`, 90). A daily `expire` job per active org deletes the sessions that started longer ago than that
  and are not `active`: their objects first, then in one transaction their rows and delivery logs, 50 at a time
  within a minute, handing the rest back to the queue. One audit event per run, `sessions.expired`, actor
  `system`/`retention`, with the counts. Shortening the retention deletes sooner, on the next run. The storage
  bucket's lifecycle rule is only the backstop and must be longer than 365 days (`infra/aws/README.md`).
- **Deleting an organisation.** Only an owner, signed in: `DELETE /api/v1/orgs/{org}` with the org's slug typed
  in the body. The org is marked `deleting` at once (the dashboard, the API and the SDK stop seeing it: `404`) and
  the audit event `org.deletion_requested` is written in the same transaction. After a grace period of seven days
  the scheduler queues a `purge_org` job: every object under the org's prefix, then every row it owns, the org row
  last (`OrgDb.purge_all`). The org's own audit log goes with it, so the record that outlives it is the worker's log
  line (`org deletion requested`, `org purged`). Until the purge runs an operator can bring the org back:
  `python -m app.cli restore-org <org_id>` (audit event `org.deletion_cancelled`, actor `operator`). A purge that
  fails (storage down) leaves the org `deleting`, is retried with backoff and asked for again each day.
- **Deleting a project.** The same, one level down (`app/tenancy/project_deletion.py`). Only an owner, signed in (an
  API token never acts above admin, so none can): `DELETE /api/v1/orgs/{org}/projects/{project}` with the project's
  slug typed in the body. The project is marked `deleting` at once (`ProjectDb.mark_deleting`, atomic, so two owners
  cannot both start it; the status it had is kept in `status_before`) and the audit event
  `project.deletion_requested` is written in the same transaction. From then on it is gone for its org: `404` on
  every route, not in any list, not counted against the project limit, its sessions cannot be opened by id, its
  integrations answer `404` (`narrow()`), its widget is refused (`sdk_keys` reads only active projects, within the
  30 s key cache) and its origin is no longer approved for a browser's preflight. Deliveries queued for it are put
  back for an hour at a time and sent if it comes back. After seven days (`DELETION_GRACE`, the org's) the scheduler
  queues a `purge_project` job: every object under the project's prefix, then every row it owns, the project's own
  last (`ProjectDb.purge_all`). **Its audit events stay**: the org's audit log is how anyone learns the project existed and who
  deleted it, and the job adds `project.purged` (actor `system`, with the counts). Until the purge runs an operator
  can bring it back as it was: `python -m app.cli restore-project <org_id> <project_id>` (audit event
  `project.deletion_cancelled`, actor `operator`). `LIFECYCLE=off` stops it like the org's jobs. A purge that fails
  (storage down) leaves the project `deleting`, is retried with backoff and asked for again each day. Restore well
  before the grace ends: one that lands while the job is already deleting can lose the rows it removed by then (the
  org's purge has the same window), though the project's own row is never removed once it is no longer `deleting`.

### Recordings after the session

A session's chunks and segments are what the browser and the SDK write. When the session is over the worker's
`finalize` job (queued in the transaction that ends it, due five minutes later, when no upload link can still be
open) turns them into `final/media.<ext>` and `final/events.json.gz` under the session's prefix and records them in
`sessions.final`. The dashboard reads two objects instead of listing the bucket and joining a hundred pieces on every
Range request. The chunks and segments stay by default (`FINALIZE_DROP_SOURCES=off`): the build that ran before this
one reads them, so a rollback still plays every recording (expand and contract, `docs/releasing.md`). Turn the setting
on once that build can no longer be rolled back to, and the job deletes them after recording the two objects;
retention removes them with the session either way. A session from before this has no `final` and is
served from its chunks as it always was. With `PLAYBACK_DIRECT=on` and `?redirect=true`, the API answers `307` to a
signed link (one hour, one object) and the browser fetches the recording from storage itself; that needs the
bucket's `GET` CORS rule (`PlaybackOrigins` in `infra/aws/storage.cfn.yaml`). Otherwise the API streams the one
object in ranges.

## Async and non-blocking rules

- Every database call is awaited on PyMongo's `AsyncMongoClient`; there is no synchronous driver anywhere.
- File I/O, boto3 and scrypt run through `asyncio.to_thread`; HTTP clients are `httpx.AsyncClient`.
- No non-database work inside a transaction callback (it may run again).
- The ticket worker claims jobs with an atomic `find_one_and_update` (`worker_claim`), so two workers or
  two processes never take the same job, and it requeues jobs a crashed worker left half-done.
- Enforced two ways: tests run async code under `blockbuster`, which fails a test that makes a blocking
  call on the event loop, and `test_architecture.py` (planned) scans `async def` bodies for blocking calls.

## Operations: CLI, configuration, start-up

Operator CLI, `python -m app.cli` (planned; it composes functions in `app/tenancy/`, it holds no doors):

| Command | Does |
|---|---|
| `migrate` | applies pending schema migrations (development and tests apply them automatically; production never does at start-up) |
| `create-org --name N --owner-email E` | creates the org and an owner invite, prints the invite token once |
| `list-orgs` | id, slug, status, counts |
| `suspend-org ID`, `resume-org ID` | changes `orgs.status` |
| `delete-org ID` | marks `deleting` |
| `restore-org ID` | built: brings back an org that is `deleting` and not yet purged (an owner's deletion has a seven-day grace) |
| `restore-project ORG PROJECT` | built: brings back a project that is `deleting` and not yet purged, as it was (active or paused) |
| `purge` | purges every org marked `deleting` and verifies |
| `verify` | integrity sweep, exit code 1 on findings |
| `reencrypt` | reseals every stored secret under the current `SECRETS_KEY` |
| `gen-key` | prints a new Fernet key for `SECRETS_KEY` |
| `seed-dev` | development only: the demo org `org_dev`, project `prj_dev` and key `pk_dev_demo` |

Configuration (`app/config.py`, built): `APP_ENV`, `MONGODB_URI`, `MONGODB_DB`, `SECRETS_KEY`,
`SECRETS_KEY_PREVIOUS`, `STORAGE_BACKEND`, `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `S3_KEY_PREFIX`,
`DEV_STORAGE_SECRET`, `OPENAI_API_KEY`, `REALTIME_MODEL`, `REALTIME_VOICE`, `DATA_DIR`, `ORG_DAILY_SESSIONS`,
`PLATFORM_DAILY_SESSIONS`. The database defaults to `showbug_dev` in development and `showbug_app` otherwise;
neither is `showbug`, which belongs to the landing page's waitlist.

**Production refuses to start** (anything but `APP_ENV` development or test) without `MONGODB_URI`,
`SECRETS_KEY`, `STORAGE_BACKEND=s3` with a bucket and region, and `OPENAI_API_KEY` (production never falls
back to the mock voice provider); and it refuses a database whose migrations are behind. A standalone
MongoDB (no replica set) is refused everywhere, because transactions need one; `scripts/dev-mongo.sh`
starts a local single-node replica set.

## Module map

```
app/db/                 the data layer. The only code that imports pymongo.
  client.py             Mongo: connect, ping, migrate, transaction, the views
  scoped.py             ScopedCollection, OrgDb, ProjectDb, IdentityDb
  guards.py             allow-lists for filters, updates, pipelines, projections, sorts
  specs.py              what each collection is and who may touch it
  system_access.py      registered purposes (the table above)
  migrate.py ddl.py migrations/   schema versions, validators, indexes
app/tenancy/            the only code that verifies credentials, mints scopes and opens doors
  scope.py ids.py tokens.py passwords.py secretbox.py storage.py errors.py        built
  sdk_auth.py           key + Origin + session token → ProjectScope; CORS preflight           planned
  dashboard_auth.py     bearer → user → membership → OrgScope + role                           planned
  accounts.py           users, sign-in, tokens, lockout (the identity door)                    planned
  invites.py            create, revoke, accept                                                 planned
  orgs.py               provision, suspend, resume, start deleting                             planned
  lifecycle.py          purge and verify deletion                                              planned
  integrity.py          the cross-tenant integrity sweep                                       planned
  jobs.py               worker claim and the abandoned-session sweeper                         planned
app/routes/             HTTP only: parse, call tenancy, use the scope it returns, answer
  sdk.py storage.py     data plane                                                             planned rewrite
  dashboard.py          control plane (and dashboard_*.py)                                     planned
app/worker/ app/tickets/   ticket pipeline: summary, draft, sinks                             planned port
app/cli.py              operator commands                                                      planned
app/state.py            typed access to what the app holds                                     planned
```

The application object holds: `app.state.mongo` (the connected `Mongo`), `settings`, `secrets` (the
`SecretBox`), `hasher` (the `PasswordHasher`), `storage_provider`, `realtime`, `worker` and `clock`. Tests build
the app with an already-connected `Mongo` and drive it with `httpx.AsyncClient(ASGITransport(app))`.

Rules that keep the map honest (`test_architecture.py`, planned): pymongo is imported only under `app/db/`;
scope constructors, `.system(…)` and `.identity()` appear only under `app/tenancy/`; routes, the worker and
the CLI never import them; every `.system("name")` names a registered purpose and appears in the table above.

## What the proof covers

The two-tenant proof builds two organisations in one database, one API process and one bucket, gives each
a project, key, members and recordings, then drives every route with every credential against every
other tenant's ids. It is expected to show that:

- no route returns, changes or deletes another tenant's row or object, and the answers are the same as for
  ids that do not exist;
- every command sent to MongoDB names its scope, and none escapes a transaction it was made in;
- an upload URL cannot be turned into a write outside its session, and a listing cannot cross a prefix;
- quotas stop a copied key, and a revoked key or a suspended org stops working on the next request;
- deleting one org removes its rows and objects and nothing of the other's;
- no response, log line or stored document contains a token, password or sink secret in the clear;
- every operation above is non-blocking.

It does **not** show: the behaviour of the real S3, Linear, OpenAI or Atlas services (they are mocked or
local until credentials are supplied); behaviour at thousands of tenants (index choice has been reasoned
about, not load-tested); resistance to a compromised host, a malicious operator, or network denial of
service; or the SDK's resistance to a hostile host page.

## Known gaps

- Reads have a 5 s server-side limit; updates and deletes have none (PyMongo offers no per-operation limit
  for them). A runaway write is bounded by its filter, which must name a key or a scope.
- MongoDB's `$regex` treats `$` as matching before a trailing newline, so a database validator could admit
  `"abc\n"`. Python-side checks use `fullmatch` and reject it, and every id reaches the database through
  Python first.
- Per-address login throttling relies on the lockout, the hasher's concurrency gate and the edge; there is
  no per-address counter for the login route yet.
- The `Origin` check does not stop a script from forging the header (see the SDK section).
- Real S3, Linear and OpenAI code paths are unverified until credentials are supplied.

## Later hooks

- **Signed launch grant**: the pilot's server signs a short-lived grant for `POST /sessions`, so a copied
  public key is useless without one. The hook is on session creation.
- **Bring your own bucket**: `S3Storage.byob(…)` exists; a project would carry its own bucket and role.
  Not reachable from the dashboard yet.
- **Database per tenant** for regulated customers: the `Mongo` kernel picks a database from the scope in
  one place.
- **Client-side field encryption** for the most sensitive fields, with a key per tenant.
- **A retention setting per project**, finer than the organisation's (the retention job itself is built: see
  "Retention, abandoned sessions and deleting an org").
- **Separate database roles** for the API, the worker and the operator, so a bug in the API process cannot
  drop a collection.
