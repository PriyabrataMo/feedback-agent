# Access control

Who can do what in Showbug: every route of the API, and the answer each kind of caller gets.

This page is generated from `apps/api/tests/access_matrix.py`. Do not edit it by hand: change that file and run

```bash
cd apps/api && uv run python tests/access_matrix.py > ../../docs/access-control.md
```

`apps/api/tests/test_access_matrix.py` sends every cell below to the real API. It fails when an answer differs, when
a refused request still wrote something, when an answer carries something its reader must not see, and when the API
has a route this page does not list. `e2e/tests/roles.spec.ts` checks the same rules in the dashboard: what each
role sees, and that what is hidden is also refused.

## The callers

| Caller | Who it is |
| --- | --- |
| Owner, Admin, Member, Viewer | A person signed in at the dashboard who is a member of the organisation, with that role. Roles are ordered: viewer < member < admin < owner. |
| Not a member | A person signed in at the dashboard who is not in this organisation (they guessed or were sent an id). |
| Signed out | No credential. |
| Expired session | A dashboard session older than seven days. |
| Suspended org | The owner, signed in, of an organisation an operator suspended. |
| Org being deleted | The owner, signed in, after asking for the organisation to be deleted (it can be restored by an operator for seven days). |
| Token | An API token (`sbp_...`) an admin made for this organisation, holding every scope. |
| Owner's token | The same, made by an owner. It acts as an admin: a token never does what only an owner may. |
| Token, no scope | An admin's token holding every scope except this route's resource. |
| Token, read-only | An admin's token holding every `:read` scope and no `:write`. |
| Viewer's token | A token with every scope whose maker is a viewer today. |
| Other org's token | Another organisation's token, with every scope. |
| Revoked token, Expired token | A token that was revoked, or is past its expiry. |

## The rules behind the tables

- **A viewer reads.** Projects, keys, sessions, recordings, comments, integrations, the delivery log, members and the
  trends. A viewer also leaves the organisation and chooses their own emails.
- **A member also triages.** State, assignee and priority of sessions, saved views, comments.
- **An admin also sets things up.** Projects, keys, origins, integrations and connections, invites and roles of
  non-owners, API tokens, the audit log, the pending invites, deleting a session.
- **Only an owner** makes or removes an owner, invites one, chooses the data retention and deletes the organisation.
- **Not a member is `404`**, the same answer as an organisation that does not exist, so ids cannot be probed. A member
  whose role is too low gets `403`.
- **An API token never widens anything.** It works in one organisation (any other is `404`), needs the route's scope
  (`403 insufficient_scope`; `x:write` includes `x:read`), acts with its maker's role today and never above admin, and
  is refused where no scope exists (`403 session_required`): API tokens, new invite links, retention, deleting a
  session or the organisation, creating an organisation.
- **The order of the checks** is: credential (`401`), then for a token whether the route takes tokens at all (`403
  session_required`), its organisation (`404`) and its scope (`403 insufficient_scope`), then membership (`404`),
  then role (`403 forbidden`), then any rule inside the route.

In the tables of an organisation's routes, `200`, `201`, `202` and `204` are success. A bare `401` is
`unauthenticated`, a bare `403` is `forbidden` (the role is too low) and a bare `404` is `not_found`; any other
refusal shows its error code.

## An organisation's routes

All under `/api/v1/orgs/{org_id}`.

### Organisation

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /` | Read the organisation | `org:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `PATCH /` | Rename it | `org:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |

### Members and invites

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /members` | List members | `members:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `PATCH /members/{user_id}`<br>a non-owner, to a non-owner role | Change a member's role | `members:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /members/{user_id}`<br>to owner | Make someone an owner | `members:write` | 200 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `owner_required` | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /members/{user_id}`<br>an owner | Change an owner's role | `members:write` | 200 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `owner_required` | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /members/{user_id}`<br>someone else | Remove someone else | `members:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /members/{user_id}`<br>an owner | Remove an owner | `members:write` | 204 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `owner_required` | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /members/{user_id}`<br>yourself | Leave the organisation | `members:write` | 204 | 204 | 204 | 204 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 204 | 404 | 401 | 401 |
| `GET /invites` | List pending invites | `members:read` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 403 | 404 | 401 | 401 |
| `POST /invites`<br>as a non-owner | Invite someone | `members:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /invites`<br>as an owner | Invite an owner | `members:write` | 201 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `owner_required` | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /invites/{invite_id}/resend`<br>a non-owner invite | Email an invite again | `members:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /invites/{invite_id}/resend`<br>an owner invite | Email an owner's invite again | `members:write` | 201 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `owner_required` | 403 `owner_required` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /invites/{invite_id}/link`<br>a non-owner invite | Make a new invite link | none: signed-in only | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `POST /invites/{invite_id}/link`<br>an owner invite | Make a new link for an owner's invite | none: signed-in only | 201 | 403 `owner_required` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `DELETE /invites/{invite_id}`<br>a non-owner invite | Revoke an invite | `members:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /invites/{invite_id}`<br>an owner invite | Revoke an owner's invite | `members:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |

- `GET /members`: Names, emails and roles of members only.
- `PATCH /members/{user_id}` (to owner): A token never touches owners, whoever made it.
- `DELETE /members/{user_id}` (yourself): The last owner cannot leave (409 `last_owner`). A token removes the person who made it, unless that person is an owner: a token never touches an owner.
- `GET /invites`: Invited addresses are not members yet, so only admins read them.
- `POST /invites` (as a non-owner): The link is in this answer once.
- `POST /invites/{invite_id}/link` (a non-owner invite): A link is a credential shown on screen: never to a token.
- `DELETE /invites/{invite_id}` (an owner invite): Taking an invite away gives nobody anything, so an admin may.

### Projects and SDK keys

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /projects` | List projects | `projects:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /projects` | Create a project | `projects:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /projects/{project_id}` | Read a project and its keys | `projects:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `PATCH /projects/{project_id}` | Change a project (name, origins, limits, status) | `projects:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /projects/{project_id}/origins` | List allowed origins | `projects:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /projects/{project_id}/origins` | Allow an origin | `projects:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /projects/{project_id}/origins` | Stop allowing an origin | `projects:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /projects/{project_id}/keys` | List SDK keys | `keys:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /projects/{project_id}/install` | Get the install snippet | `keys:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /projects/{project_id}/keys` | Create an SDK key | `keys:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /projects/{project_id}/keys/{key_id}` | Revoke an SDK key | `keys:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |

- `GET /projects/{project_id}/keys`: A public key is not a secret: it ships in the customer's page.

### Sessions and media

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /sessions` | List sessions | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /sessions/counts` | Count what needs triage | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /sessions/{session_id}` | Read a session | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /sessions/{session_id}/events` | Read the page replay | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /sessions/{session_id}/media` | Download the recording | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /sessions/{session_id}/ticket/retry` | Send a session to its integrations again | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /sessions/{session_id}` | Delete a session and its recording | none: signed-in only | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |

- `GET /sessions`: Transcripts, summaries and the reporter's id are in the list.
- `DELETE /sessions/{session_id}`: Erasing a recording has no scope, so no token can.

### Triage, saved views and comments

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `PATCH /sessions/{session_id}` | Triage a session (state, assignee, priority) | `sessions:write` | 200 | 200 | 200 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /sessions/bulk` | Triage several sessions | `sessions:write` | 200 | 200 | 200 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /views` | List saved views | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /views` | Save a view | `sessions:write` | 201 | 201 | 201 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /views/{view_id}`<br>your own | Change your own view | `sessions:write` | 200 | 200 | 200 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /views/{view_id}`<br>someone else's shared view, rename | Rename someone else's shared view | `sessions:write` | 403 `view_owner_only` | 403 `view_owner_only` | 403 `view_owner_only` | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `view_owner_only` | 403 `view_owner_only` | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /views/{view_id}`<br>someone else's shared view, unshare | Take someone else's view off the shared list | `sessions:write` | 200 | 200 | 403 `view_owner_only` | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /views/{view_id}`<br>someone else's personal view | Change someone else's personal view | `sessions:write` | 404 | 404 | 404 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 404 | 404 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /views/{view_id}`<br>your own | Delete your own view | `sessions:write` | 204 | 204 | 204 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /views/{view_id}`<br>someone else's shared view | Delete someone else's shared view | `sessions:write` | 204 | 204 | 403 `view_owner_only` | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /views/{view_id}`<br>someone else's personal view | Delete someone else's personal view | `sessions:write` | 404 | 404 | 404 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 404 | 404 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /sessions/{session_id}/comments` | Read a session's comments | `comments:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /sessions/{session_id}/comments` | Comment on a session | `comments:write` | 201 | 201 | 201 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /sessions/{session_id}/comments/{comment_id}`<br>your own | Edit your own comment | `comments:write` | 200 | 200 | 200 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /sessions/{session_id}/comments/{comment_id}`<br>someone else's | Edit someone else's comment | `comments:write` | 403 | 403 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 | 403 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /sessions/{session_id}/comments/{comment_id}`<br>your own | Delete your own comment | `comments:write` | 204 | 204 | 204 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /sessions/{session_id}/comments/{comment_id}`<br>someone else's | Delete someone else's comment | `comments:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 | 403 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |

- `GET /views`: The caller's own and the shared ones. Never another person's personal view.
- `PATCH /views/{view_id}` (someone else's personal view): It does not exist for anyone but its owner.
- `GET /sessions/{session_id}/comments`: With each author's and mentioned member's name and email.
- `DELETE /sessions/{session_id}/comments/{comment_id}` (someone else's): An admin at a browser may; a token never deletes another person's words.

### Destinations and connections

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /projects/{project_id}/integrations` | List a project's integrations | `integrations:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /projects/{project_id}/integrations/deliveries` | Read the delivery log | `integrations:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/deliveries/{delivery_id}/retry` | Retry a delivery | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations` | Send reports to Linear or GitHub | `integrations:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/webhook` | Create a webhook | `integrations:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/slack` | Post reports to Slack | `integrations:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `PATCH /projects/{project_id}/integrations/{destination_id}` | Change, pause or resume an integration | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/{destination_id}/test` | Test an integration | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/{destination_id}/test-issue` | Open a test issue | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /projects/{project_id}/integrations/{destination_id}/rotate-secret` | Rotate a webhook's signing secret | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /projects/{project_id}/integrations/{destination_id}` | Remove an integration | `integrations:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /connections` | List the organisation's connections | `integrations:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `POST /connections/linear/api-key` | Connect Linear with an API key | `integrations:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /connections/github/pat` | Connect GitHub with a token | `integrations:write` | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 201 | 201 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `POST /connections/{provider}/oauth` | Start connecting in a browser | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `GET /connections/{connection_id}/options` | List a connection's teams or repositories | `integrations:read` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 403 | 404 | 401 | 401 |
| `POST /connections/{connection_id}/test` | Test a connection | `integrations:write` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |
| `DELETE /connections/{connection_id}` | Disconnect Linear or GitHub | `integrations:write` | 204 | 204 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 204 | 204 | 403 `insufficient_scope` | 403 `insufficient_scope` | 403 | 404 | 401 | 401 |

- `GET /projects/{project_id}/integrations`: A webhook's address is shown; signing secrets, keys and Slack URLs never.
- `POST /projects/{project_id}/integrations/webhook`: The signing secret is in this answer once.
- `POST /projects/{project_id}/integrations/{destination_id}/rotate-secret`: The new secret is in this answer once.
- `GET /connections`: Who each is connected as. Never a credential.
- `GET /connections/{connection_id}/options`: Read live from the provider with the stored credential, so admins only.

### Notifications

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /notifications/preferences` | Read your own email preferences | `notifications:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `PUT /notifications/preferences` | Change your own email preferences | `notifications:write` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 403 `insufficient_scope` | 200 | 404 | 401 | 401 |

- `GET /notifications/preferences`: Only the caller's own.

### Audit log

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /audit` | Read the audit log | `audit:read` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 403 | 404 | 401 | 401 |

### Insights

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /stats` | Read the trends | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |
| `GET /sessions/facets` | Count sessions by environment | `sessions:read` | 200 | 200 | 200 | 200 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 200 | 404 | 401 | 401 |

- `GET /stats`: `delivery` is null for a token without `integrations:read`.

### Usage

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /usage` | Read the plan and the usage | `usage:read` | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 200 | 200 | 403 `insufficient_scope` | 200 | 403 | 404 | 401 | 401 |
| `GET /usage`<br>a period that is not a month | Ask for a period that is not a month | `usage:read` | 422 `invalid_period` | 422 `invalid_period` | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 422 `invalid_period` | 422 `invalid_period` | 403 `insufficient_scope` | 422 `invalid_period` | 403 | 404 | 401 | 401 |

- `GET /usage`: The plan, the period's meters, each project's usage and the last six periods, of this organisation only. No estimated cost: that is in the operator's report alone.
- `GET /usage` (a period that is not a month): Checked after who is asking: a member or viewer gets `403`, not `422`.

### API tokens

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /tokens` | List API tokens | none: signed-in only | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `POST /tokens` | Create an API token | none: signed-in only | 201 | 201 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `DELETE /tokens/{token_id}` | Revoke an API token | none: signed-in only | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |

- `GET /tokens`: Name, scopes and the last four characters. Never the secret.
- `POST /tokens`: The secret is in this answer once. A token can never make a token.

### Retention and deleting the organisation

| Route | What | Token scope | Owner | Admin | Member | Viewer | Not a member | Signed out | Expired session | Suspended org | Org being deleted | Token | Owner's token | Token, no scope | Token, read-only | Viewer's token | Other org's token | Revoked token | Expired token |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /retention` | Read the data retention | none: signed-in only | 200 | 200 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `PUT /retention` | Choose the data retention | none: signed-in only | 200 | 403 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |
| `DELETE /` | Delete the organisation | none: signed-in only | 202 | 403 | 403 | 403 | 404 | 401 | 401 | 403 `org_suspended` | 404 | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 403 `session_required` | 401 | 401 |

## Everything else

These routes are not about one organisation's members, so each row says who is calling.

### Health and the API's own description

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `GET /healthz` | Liveness | Anyone | 200 |
| `GET /readyz` | Readiness, with queue counts | Anyone | 200 |
| `GET /api/v1/openapi.json` | The machine API's description | Anyone | 200 |

- `GET /readyz`: Counts of queued work across all organisations; no names, ids or content.

### Sign-in and account

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `GET /api/v1/auth/methods` | Which sign-in methods are on | Anyone | 200 |
| `POST /api/v1/auth/google` | Sign in with Google | Anyone, Google not configured | 503 `google_not_configured` |
|  |  | A token Google did not sign | 401 `invalid_google_token` |
| `POST /api/v1/auth/dev` | Sign in as any address (development only) | Anyone, outside production | 200 |
|  |  | Anyone, in production | 404 `not_found` |
| `POST /api/v1/auth/demo` | The single demo account | Anyone, demo sign-in not configured | 404 `not_found` |
|  |  | A wrong password | 401 `invalid_credentials` |
|  |  | The demo account's password | 200 |
| `POST /api/v1/auth/logout` | Sign out | Signed in | 204 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |
| `GET /api/v1/me` | Who the credential is | Signed in | 200 |
|  |  | An API token | 200 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An expired session | 401 `unauthenticated` |
|  |  | A revoked token | 401 `unauthenticated` |
|  |  | A disabled account | 401 `unauthenticated` |
| `POST /api/v1/orgs` | Create an organisation | Signed in | 201 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |

- `POST /api/v1/auth/logout`: Ends the session it is called with, nothing else.
- `GET /api/v1/me`: A person sees only their own organisations; a token only its one.

### Invite links

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `GET /api/v1/invites/{token}` | What an invite link offers | Anyone holding the link | 200 |
|  |  | A link nobody made | 404 `not_found` |
|  |  | An expired link | 404 `not_found` |
|  |  | A revoked link | 404 `not_found` |
|  |  | A link that was already used | 404 `not_found` |
| `POST /api/v1/invites/{token}/accept` | Join the organisation | The invited address, signed in | 200 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | Someone else, signed in | 403 `invite_email_mismatch` |
|  |  | An API token | 403 `session_required` |
|  |  | An expired link | 404 `not_found` |
|  |  | A revoked link | 404 `not_found` |
|  |  | A link that was already used | 404 `not_found` |

- `GET /api/v1/invites/{token}`: Shows the organisation's name, the invited address and the role. The link is the credential.

### Browser sign-in for the CLI (device login)

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `POST /api/v1/device/code` | A terminal asks to sign in | Anyone | 200 |
| `POST /api/v1/device/token` | The terminal collects its token | The device code, once approved | 200 |
|  |  | The device code, not yet approved | 400 `authorization_pending` |
|  |  | The same code a second time | 400 `invalid_device_code` |
|  |  | A code nobody was given | 400 `invalid_device_code` |
|  |  | A denied request | 400 `access_denied` |
| `GET /api/v1/device/requests/{user_code}` | What a terminal is asking for | Signed in | 200 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |
|  |  | A code nobody was given | 404 `not_found` |
| `POST /api/v1/device/requests/{user_code}/approve` | Approve it for an organisation | An owner, for their org | 200 |
|  |  | An admin, for their org | 200 |
|  |  | A member, for their org | 403 `forbidden` |
|  |  | A viewer, for their org | 403 `forbidden` |
|  |  | Someone, for an org they are not in | 404 `not_found` |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |
| `POST /api/v1/device/requests/{user_code}/deny` | Refuse it | Signed in | 200 |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |

- `POST /api/v1/device/code`: Limited per address. Gives nothing until a signed-in admin approves.
- `GET /api/v1/device/requests/{user_code}`: Lists only the organisations the person owns or administers.
- `POST /api/v1/device/requests/{user_code}/approve`: Makes an API token, so the rule is the token page's: a signed-in owner or admin.

### Integration callbacks

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `POST /api/v1/integrations/oauth/complete` | Finish connecting Linear or GitHub | The admin who started it | 200 |
|  |  | Someone else, with that admin's state | 422 `invalid_state` |
|  |  | A state nobody was given | 422 `invalid_state` |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | An API token | 403 `session_required` |
| `POST /api/v1/integrations/github/webhook` | GitHub tells us about an installation | GitHub, signed with the App's secret | 204 |
|  |  | An unsigned request | 401 `unauthenticated` |
|  |  | A wrong signature | 401 `unauthenticated` |

### MCP

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `POST /mcp` | An agent's tools | An API token | 200 |
|  |  | A dashboard session | 401 `unauthenticated` |
|  |  | Signed out | 401 `unauthenticated` |
|  |  | A revoked token | 401 `unauthenticated` |
| `GET /mcp` | No stream | Anyone | 405 `method_not_allowed` |
| `DELETE /mcp` | No session to end | Anyone | 405 `method_not_allowed` |

- `POST /mcp`: Each tool runs the organisation's route with the same token, so the tables above apply. The tool list shows only what the token's scopes allow.

### Widget (public key and Origin)

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `POST /api/v1/sessions` | Start a report | A project's key, from an allowed origin | 201 |
|  |  | A page on another origin | 403 `origin_not_allowed` |
|  |  | No Origin header (a script) | 403 `origin_not_allowed` |
|  |  | A revoked key | 401 `invalid_key` |
|  |  | The key of one project, the origin of another | 403 `origin_not_allowed` |
|  |  | A key nobody made | 401 `invalid_key` |
|  |  | No key | 401 `invalid_key` |
|  |  | A suspended project's key | 401 `invalid_key` |
|  |  | A suspended organisation's key | 401 `invalid_key` |
|  |  | An organisation being deleted | 401 `invalid_key` |
|  |  | A dashboard session and no key | 401 `invalid_key` |
|  |  | The built-in dev key, in production | 401 `invalid_key` |
| `POST /api/v1/sessions/{session_id}/realtime` | Open the voice call | The session's own project key, from its origin | 201 |
|  |  | Another organisation's key and origin | 404 `not_found` |
|  |  | Another project's key in the same org | 404 `not_found` |
|  |  | A page on another origin | 403 `origin_not_allowed` |
|  |  | No Origin header (a script) | 403 `origin_not_allowed` |
|  |  | A revoked key | 401 `invalid_key` |
| `POST /api/v1/sessions/{session_id}/upload-url` | Get a URL to upload a recording chunk to | The session's own project key, from its origin | 200 |
|  |  | Another organisation's key and origin | 404 `not_found` |
|  |  | Another project's key in the same org | 404 `not_found` |
|  |  | A page on another origin | 403 `origin_not_allowed` |
|  |  | No Origin header (a script) | 403 `origin_not_allowed` |
|  |  | A revoked key | 401 `invalid_key` |
| `POST /api/v1/sessions/{session_id}/events` | Send page-replay events | The session's own project key, from its origin | 200 |
|  |  | Another organisation's key and origin | 404 `not_found` |
|  |  | Another project's key in the same org | 404 `not_found` |
|  |  | A page on another origin | 403 `origin_not_allowed` |
|  |  | No Origin header (a script) | 403 `origin_not_allowed` |
|  |  | A revoked key | 401 `invalid_key` |
| `POST /api/v1/sessions/{session_id}/end` | End the report | The session's own project key, from its origin | 200 |
|  |  | Another organisation's key and origin | 404 `not_found` |
|  |  | Another project's key in the same org | 404 `not_found` |
|  |  | A page on another origin | 403 `origin_not_allowed` |
|  |  | No Origin header (a script) | 403 `origin_not_allowed` |
|  |  | A revoked key | 401 `invalid_key` |

- `POST /api/v1/sessions`: `Origin` is a browser control, not authentication: scripts are held back by quotas and by revoking the key.

### Public demo

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `POST /api/v1/demo/status` | Whether the demo can take another report | The demo's key, from its origin | 200 |
|  |  | A customer's key | 404 `not_found` |
|  |  | The demo's key, from another origin | 403 `origin_not_allowed` |
|  |  | A key nobody made | 401 `invalid_key` |
| `POST /api/v1/demo/sessions/{session_id}` | A visitor's own report, redacted | The visitor's view token | 200 |
|  |  | A wrong token | 404 `not_found` |
|  |  | No token | 404 `not_found` |
|  |  | Another visitor's token | 404 `not_found` |
|  |  | A customer's key and session | 404 `not_found` |
|  |  | The demo's key, a customer's session | 404 `not_found` |

- `POST /api/v1/demo/sessions/{session_id}`: Never the recording, the replay, the address or the user agent.

### Development storage

| Route | What | Caller | Answer |
| --- | --- | --- | --- |
| `PUT /api/v1/storage/{key:path}` | Upload to the development disk | A URL this server signed | 200 |
|  |  | No signature | 403 |
|  |  | A signature for another object | 403 |
|  |  | Anyone, in production | 404 |
| `GET /api/v1/storage/{key:path}` | Read from the development disk | A URL this server signed | 200 |
|  |  | No signature | 403 |
|  |  | An upload's signature | 403 |
|  |  | Anyone, in production | 404 |

- `PUT /api/v1/storage/{key:path}`: Stands in for S3's presigned URLs outside production, where it does not exist.

## Not true yet

The tables say what should happen. These cells do not hold until their fix is merged:

- `DELETE /members/{user_id} (yourself)` as **Owner's token**: an owner's token removes the owner who made it (`204`) when the organisation has another owner. Fixed on `fix/access-token-owner-leave`.

## What an answer never contains

Checked on every allowed cell above:

- **Secrets, to anyone**: a connection's Linear key or GitHub token, a webhook's signing secret, a Slack webhook URL,
  an API token's secret, an invite link's token, a dashboard session token, a password hash, or any stored hash or
  sealed value. The four that are shown once (a new API token, a new invite link, a new webhook's secret, a rotated
  one) are in the answer that makes them and in no later one.
- **Another organisation's data**: no name, email, key, token, session, comment or integration of an organisation
  the caller is not in. (`test_isolation_every_route.py` attacks this from the other side, with the other
  organisation's ids.)
- **To a member or viewer**: the addresses of people who were invited but have not joined, the names of API tokens,
  and the audit log. Those are an admin's.
- **Emails**: members see each other's name and email (the members list, comments, saved views' owners). Nobody sees
  the email of a person outside the organisation, except an admin reading the invites they sent.

## The operator's CLI

`python -m app.cli ...` (`apps/api/app/cli.py`) is not an HTTP surface: it runs on the server with the database's
credentials, so whoever can run it can do everything. It is how an operator sets a retention longer than an owner
can choose, restores an organisation inside its deletion grace period, and makes the public demo's project. None
of that is reachable through any route above.
