/**
 * A fake Linear (GraphQL) and a fake GitHub (REST), on fixed ports, for the API to create issues in. One process serves
 * every parallel test: all of its state is kept per credential, and each test brings credentials of its own, so
 * nothing one test does reaches another. Only what Showbug calls is answered.
 *
 *   a Linear key `lin_api_<name>` is the workspace `<name>`; a GitHub token `github_pat_<name>` is the user `<name>`.
 *   Anything containing `revoked` is refused with 401.
 *   POST /__fail      {credential, status, times, retryAfter?, message?, on?}  answer the next `times` issue creations
 *                     (or, with `on`, GitHub's `repos` or `labels` lists) with `status` and `Retry-After: <retryAfter>`
 *                     (default 1; null sends none)
 *   POST /__hold      {credential, hold, on?}      while `hold` is true, issue creations (or the `on` list) wait
 *                     (unanswered) until it is false
 *   GET  /__issues?credential=...                  the issues created with that credential (with `closed`)
 *
 * GitHub `/user/repos` is paged (`page`, `per_page`) and lists, besides `<user>/shop` and `<user>/api`, a repository the
 * token may only read (`permissions.push` false). A user whose name contains `many` also has 150 `<user>/lib-NNN`;
 * one whose name contains `noaccess` has only the read-only one, and one whose name contains `bare` also has
 * `<user>/bare`, which has no labels.
 *
 * Linear OAuth: `POST /oauth/token` and `/oauth/revoke` answer as Linear's token endpoint does. The code `code_<name>`
 * grants the workspace `<name>`; each access token is `lin_api_<name>~<n>` (the `~<n>` only tells grants apart, the
 * workspace and its issues stay `lin_api_<name>`), a refresh token is single use, and a token made `expired` is
 * refused with 401 until it is refreshed.
 *   POST /__expire     {credential}                 the workspace's current access token has run out
 *   GET  /__oauth?credential=...                    what the token endpoint was asked, and what it handed out
 *
 * Slack's incoming webhooks are answered on the Linear port too (hooks.slack.com points there): each webhook path is a
 * channel of its own. A path containing `gone` answers 404 `no_service`, as Slack does for a removed webhook.
 *   GET  /__slack?path=/services/...               the messages posted to that webhook
 */
import http from "node:http";

const LINEAR_PORT = Number(process.env.E2E_LINEAR_PORT ?? 8116);
const GITHUB_PORT = Number(process.env.E2E_GITHUB_PORT ?? 8117);

type Issue = {
  id: string;
  key: string;
  title: string;
  body: string;
  labels: string[];
  target: string;
  /** GitHub: the issue was closed. Linear: it was archived. */
  closed: boolean;
};
const issues = new Map<string, Issue[]>();
const slackPosts = new Map<string, unknown[]>();
const failing = new Map<
  string,
  { status: number; times: number; retryAfter: string | null; message: string }
>();
const holds = new Map<string, { until: Promise<void>; release: () => void }>();

type Grant = {
  /** The `code_verifier` of every code exchange, to check against the challenge the authorize URL carried. */
  exchanges: { verifier: string; clientId: string; redirectUri: string }[];
  refreshes: number;
  issued: number;
  access: string;
  refresh: string;
  /** Access tokens that have run out. */
  expired: Set<string>;
  revoked: string[];
};
const grants = new Map<string, Grant>();
const grantOf = (credential: string): Grant => {
  let grant = grants.get(credential);
  if (!grant)
    grants.set(
      credential,
      (grant = {
        exchanges: [],
        refreshes: 0,
        issued: 0,
        access: "",
        refresh: "",
        expired: new Set(),
        revoked: [],
      }),
    );
  return grant;
};

/** What a failure or a hold is set on: issue creations, or one of GitHub's lists. */
type On = "issues" | "repos" | "labels";
const at = (credential: string, on: On = "issues") => `${credential}|${on}`;

/** Resolves once no hold is set for this credential (and `on`). */
const held = (credential: string, on?: On) =>
  holds.get(at(credential, on))?.until;

const read = (request: http.IncomingMessage) =>
  new Promise<string>((resolve) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks).toString()));
  });

const send = (
  response: http.ServerResponse,
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
) =>
  response
    .writeHead(status, { "content-type": "application/json", ...headers })
    .end(body === undefined ? undefined : JSON.stringify(body));

/** A scripted failure for this credential's next issue creation (or `on` list), if one is set. */
function failure(credential: string, response: http.ServerResponse, on?: On) {
  const next = failing.get(at(credential, on));
  if (!next || next.times <= 0) return false;
  next.times -= 1;
  send(
    response,
    next.status,
    { message: next.message },
    next.retryAfter === null ? {} : { "retry-after": next.retryAfter },
  );
  return true;
}

/** The control endpoints, answered on both ports. */
async function control(
  request: http.IncomingMessage,
  response: http.ServerResponse,
): Promise<boolean> {
  const url = new URL(request.url ?? "/", "http://fake");
  if (url.pathname === "/health")
    return (send(response, 200, { ok: true }), true);
  if (url.pathname === "/__fail" && request.method === "POST") {
    const { credential, status, times, retryAfter, message, on } = JSON.parse(
      await read(request),
    );
    failing.set(at(credential, on), {
      status,
      times,
      retryAfter: retryAfter === undefined ? "1" : retryAfter,
      message: message ?? "scripted failure",
    });
    return (send(response, 204, undefined), true);
  }
  if (url.pathname === "/__hold" && request.method === "POST") {
    const { credential, hold, on } = JSON.parse(await read(request));
    const key = at(credential, on);
    holds.get(key)?.release();
    holds.delete(key);
    if (hold) {
      let release = () => {};
      const until = new Promise<void>((resolve) => (release = resolve));
      holds.set(key, { until, release });
    }
    return (send(response, 204, undefined), true);
  }
  if (url.pathname === "/__expire" && request.method === "POST") {
    const { credential } = JSON.parse(await read(request));
    const grant = grantOf(credential);
    grant.expired.add(grant.access);
    return (send(response, 204, undefined), true);
  }
  if (url.pathname === "/__oauth") {
    const grant = grantOf(url.searchParams.get("credential") ?? "");
    return (
      send(response, 200, {
        exchanges: grant.exchanges,
        refreshes: grant.refreshes,
        access: grant.access,
        revoked: grant.revoked,
      }),
      true
    );
  }
  if (url.pathname === "/__slack") {
    const found = slackPosts.get(url.searchParams.get("path") ?? "") ?? [];
    return (send(response, 200, found), true);
  }
  if (url.pathname === "/__issues") {
    const found = issues.get(url.searchParams.get("credential") ?? "") ?? [];
    return (send(response, 200, found), true);
  }
  return false;
}

// --- Linear ---------------------------------------------------------------------------------------

const TEAMS = [
  { id: "team-eng", key: "ENG", name: "Engineering" },
  { id: "team-ops", key: "OPS", name: "Operations" },
];

/** Linear's token endpoint: the code exchange, the refresh and the revoke, form-encoded as the real one expects. */
async function linearOAuth(
  request: http.IncomingMessage,
  response: http.ServerResponse,
) {
  const form = new URLSearchParams(await read(request));
  const refused = () => send(response, 400, { error: "invalid_grant" });
  if (request.url === "/oauth/revoke") {
    const token = form.get("token") ?? "";
    grantOf(token.replace(/~.*$/, "")).revoked.push(token);
    return send(response, 200, {});
  }
  if (request.url !== "/oauth/token") return send(response, 404, {});
  const issue = (name: string) => {
    const credential = `lin_api_${name}`;
    const grant = grantOf(credential);
    grant.issued += 1;
    grant.access = `${credential}~${grant.issued}`;
    grant.refresh = `lin_refresh_${name}~${grant.issued}`;
    return send(response, 200, {
      access_token: grant.access,
      refresh_token: grant.refresh,
      token_type: "Bearer",
      expires_in: 3600,
    });
  };
  if (form.get("grant_type") === "authorization_code") {
    const code = form.get("code") ?? "";
    const verifier = form.get("code_verifier") ?? "";
    if (!code.startsWith("code_") || code.includes("revoked") || !verifier)
      return refused();
    const name = code.slice("code_".length);
    grantOf(`lin_api_${name}`).exchanges.push({
      verifier,
      clientId: form.get("client_id") ?? "",
      redirectUri: form.get("redirect_uri") ?? "",
    });
    return issue(name);
  }
  if (form.get("grant_type") === "refresh_token") {
    const token = form.get("refresh_token") ?? "";
    const name = /^lin_refresh_(.+)~\d+$/.exec(token)?.[1];
    // Single use: a refresh token that has been exchanged once is dead.
    if (!name || grantOf(`lin_api_${name}`).refresh !== token) return refused();
    grantOf(`lin_api_${name}`).refreshes += 1;
    return issue(name);
  }
  return refused();
}

// --- Slack ----------------------------------------------------------------------------------------

/** An incoming webhook: Slack answers a plain-text `ok`, or a one-word reason. */
async function slack(
  request: http.IncomingMessage,
  response: http.ServerResponse,
  path: string,
) {
  const body = await read(request);
  if (request.method !== "POST")
    return response.writeHead(405).end("invalid_method");
  if (path.includes("gone"))
    return response
      .writeHead(404, { "content-type": "text/plain" })
      .end("no_service");
  slackPosts.set(path, [...(slackPosts.get(path) ?? []), JSON.parse(body)]);
  response.writeHead(200, { "content-type": "text/plain" }).end("ok");
}

async function linear(
  request: http.IncomingMessage,
  response: http.ServerResponse,
) {
  if (await control(request, response)) return;
  if (request.url?.startsWith("/oauth/")) return linearOAuth(request, response);
  const path = new URL(request.url ?? "/", "http://fake").pathname;
  if (/^\/(services|workflows|triggers)\//.test(path))
    return slack(request, response, path);
  const token = String(request.headers.authorization ?? "").replace(
    /^Bearer /,
    "",
  );
  const credential = token.replace(/~.*$/, ""); // an OAuth token belongs to its workspace's credential
  if (
    !credential.startsWith("lin_api_") ||
    credential.includes("revoked") ||
    grantOf(credential).expired.has(token)
  )
    return send(response, 401, {
      errors: [{ message: "Authentication required" }],
    });
  const workspace = credential.slice("lin_api_".length);
  const { query, variables } = JSON.parse(await read(request));
  const mine = issues.get(credential) ?? [];
  if (query.includes("viewer"))
    return send(response, 200, {
      data: {
        viewer: { id: "usr-1", name: "Dana" },
        organization: {
          id: `org-${workspace}`,
          name: workspace,
          urlKey: workspace,
        },
      },
    });
  if (query.includes("TeamOptions"))
    return send(response, 200, {
      data: {
        team: {
          labels: {
            nodes: [
              { id: "lab-bug", name: "Bug" },
              { id: "lab-ux", name: "UX" },
            ],
          },
          projects: { nodes: [{ id: "prj-web", name: "Web app" }] },
        },
      },
    });
  if (query.includes("teams("))
    return send(response, 200, { data: { teams: { nodes: TEAMS } } });
  if (query.includes("issueCreate")) {
    await held(credential);
    if (failure(credential, response)) return;
    const input = variables.input;
    let issue = mine.find((i) => i.id === input.id);
    if (!issue) {
      const key = `${TEAMS.find((t) => t.id === input.teamId)?.key ?? "ENG"}-${mine.length + 1}`;
      issue = {
        id: input.id,
        key,
        title: input.title,
        body: input.description,
        labels: input.labelIds ?? [],
        target: input.teamId,
        closed: false,
      };
      issues.set(credential, [...mine, issue]);
    }
    return send(response, 200, {
      data: {
        issueCreate: {
          success: true,
          issue: {
            id: issue.id,
            identifier: issue.key,
            url: `https://linear.test/${workspace}/issue/${issue.key}`,
          },
        },
      },
    });
  }
  if (query.includes("issueArchive")) {
    const issue = mine.find((i) => i.id === variables.id);
    if (issue) issue.closed = true;
    return send(response, 200, {
      data: { issueArchive: { success: Boolean(issue) } },
    });
  }
  if (query.includes("IssueLookup")) {
    const issue = mine.find((i) => i.id === variables.id);
    return issue
      ? send(response, 200, {
          data: {
            issue: {
              id: issue.id,
              identifier: issue.key,
              url: `https://linear.test/${workspace}/issue/${issue.key}`,
            },
          },
        })
      : send(response, 200, { errors: [{ message: "Entity not found" }] });
  }
  send(response, 400, { errors: [{ message: "unsupported query" }] });
}

// --- GitHub ---------------------------------------------------------------------------------------

/**
 * GitHub App installation, for the API's `GITHUB_APP_*` settings of the suite. The code `code_<login>~<installation>`
 * is what GitHub puts on the setup redirect: it is traded at `github.com/login/oauth/access_token` for a user token
 * (`ghu_<login>~<installation>`), which lists the installations that user can access. An installation token
 * (`POST /app/installations/<id>/access_tokens`, signed with the App's key) is `github_pat_<login>`: from there on the
 * installation is a repository list and an issue list like any other credential's.
 *   GET /__app?installation=<id>   {login, mints: how many installation tokens were minted, appIds: the JWT issuers}
 */
const installations = new Map<
  string,
  { login: string; mints: number; appIds: string[] }
>();

async function githubApp(
  request: http.IncomingMessage,
  response: http.ServerResponse,
  url: URL,
): Promise<boolean> {
  const bearer = String(request.headers.authorization ?? "").replace(
    /^Bearer /,
    "",
  );
  if (url.pathname === "/__app") {
    const found = installations.get(url.searchParams.get("installation") ?? "");
    return (send(response, found ? 200 : 404, found ?? {}), true);
  }
  if (
    url.pathname === "/login/oauth/access_token" &&
    request.method === "POST"
  ) {
    const form = new URLSearchParams(await read(request));
    const code = form.get("code") ?? "";
    const parsed = /^code_(.+)~(\d+)$/.exec(code);
    if (!parsed || code.includes("revoked") || !form.get("client_secret"))
      return (send(response, 200, { error: "bad_verification_code" }), true);
    return (
      send(response, 200, { access_token: `ghu_${parsed[1]}~${parsed[2]}` }),
      true
    );
  }
  if (url.pathname === "/user/installations" && bearer.startsWith("ghu_")) {
    const [login, id] = bearer.slice("ghu_".length).split("~");
    installations.set(
      id!,
      installations.get(id!) ?? {
        login: login!,
        mints: 0,
        appIds: [],
      },
    );
    return (
      send(response, 200, {
        installations: [{ id: Number(id), account: { login } }],
      }),
      true
    );
  }
  const mint = /^\/app\/installations\/(\d+)\/access_tokens$/.exec(
    url.pathname,
  );
  if (mint && request.method === "POST") {
    const found = installations.get(mint[1]!);
    const claims = bearer.split(".");
    if (!found || claims.length !== 3)
      return (
        send(response, 401, { message: "A JSON web token is required" }),
        true
      );
    found.mints += 1;
    found.appIds.push(
      String(JSON.parse(Buffer.from(claims[1]!, "base64url").toString()).iss),
    );
    return (
      send(response, 201, {
        token: `github_pat_${found.login}`,
        expires_at: new Date(Date.now() + 3_600_000).toISOString(),
      }),
      true
    );
  }
  if (url.pathname === "/installation/repositories") {
    if (!bearer.startsWith("github_pat_") || bearer.includes("revoked"))
      return (send(response, 401, { message: "Bad credentials" }), true);
    const login = bearer.slice("github_pat_".length);
    return (
      send(response, 200, {
        repositories: [
          { id: 21, full_name: `${login}/shop`, has_issues: true },
          { id: 22, full_name: `${login}/api`, has_issues: true },
        ],
      }),
      true
    );
  }
  return false;
}

async function github(
  request: http.IncomingMessage,
  response: http.ServerResponse,
) {
  if (await control(request, response)) return;
  const url = new URL(request.url ?? "/", "http://fake");
  if (await githubApp(request, response, url)) return;
  const credential = String(request.headers.authorization ?? "").replace(
    /^Bearer /,
    "",
  );
  if (!credential.startsWith("github_pat_") || credential.includes("revoked"))
    return send(response, 401, { message: "Bad credentials" });
  const user = credential.slice("github_pat_".length);
  const mine = issues.get(credential) ?? [];
  if (url.pathname === "/user")
    return send(response, 200, { login: user, id: 1 });
  if (url.pathname === "/user/repos") {
    await held(credential, "repos");
    if (failure(credential, response, "repos")) return;
    const push = { admin: false, push: true, pull: true };
    const all = [
      {
        id: 11,
        full_name: `${user}/shop`,
        has_issues: true,
        permissions: push,
      },
      {
        id: 13,
        full_name: `${user}/zz-readonly`,
        has_issues: true,
        permissions: { admin: false, push: false, pull: true },
      },
      { id: 12, full_name: `${user}/api`, has_issues: true, permissions: push },
      ...(user.includes("many")
        ? Array.from({ length: 150 }, (_, i) => ({
            id: 1000 + i,
            full_name: `${user}/lib-${String(149 - i).padStart(3, "0")}`,
            has_issues: true,
            permissions: push,
          }))
        : []),
      ...(user.includes("bare")
        ? [
            {
              id: 14,
              full_name: `${user}/bare`,
              has_issues: true,
              permissions: push,
            },
          ]
        : []),
    ];
    // A token that may push nowhere: only the read-only repository.
    if (user.includes("noaccess")) all.splice(0, all.length, all[1]!);
    const per = Number(url.searchParams.get("per_page") ?? 30);
    const page = Number(url.searchParams.get("page") ?? 1);
    return send(response, 200, all.slice((page - 1) * per, page * per));
  }
  const closing = /^\/repos\/([^/]+\/[^/]+)\/issues\/(\d+)$/.exec(url.pathname);
  if (closing && request.method === "PATCH") {
    const issue = mine.find(
      (i) => i.target === closing[1] && i.key === closing[2],
    );
    if (!issue) return send(response, 404, { message: "Not Found" });
    issue.closed = JSON.parse(await read(request)).state === "closed";
    return send(response, 200, {
      number: Number(issue.key),
      state: issue.closed ? "closed" : "open",
      html_url: `https://github.test/${closing[1]}/issues/${issue.key}`,
    });
  }
  const repo = /^\/repos\/([^/]+\/[^/]+)\/(labels|issues)$/.exec(url.pathname);
  if (!repo) return send(response, 404, { message: "Not Found" });
  if (repo[2] === "labels") {
    await held(credential, "labels");
    if (failure(credential, response, "labels")) return;
    if (repo[1].endsWith("/bare")) return send(response, 200, []);
    return send(response, 200, [
      { name: "bug" },
      { name: "needs-triage" },
      { name: "showbug" },
      { name: "ux" },
    ]);
  }
  if (request.method === "GET")
    return send(
      response,
      200,
      mine
        .filter((i) => i.target === repo[1])
        .map((i) => ({
          number: Number(i.key),
          body: i.body,
          html_url: `https://github.test/${repo[1]}/issues/${i.key}`,
        })),
    );
  await held(credential);
  if (failure(credential, response)) return;
  const input = JSON.parse(await read(request));
  const number = mine.length + 1;
  issues.set(credential, [
    ...mine,
    {
      id: String(number),
      key: String(number),
      title: input.title,
      body: input.body,
      labels: input.labels ?? [],
      target: repo[1],
      closed: false,
    },
  ]);
  send(response, 201, {
    number,
    html_url: `https://github.test/${repo[1]}/issues/${number}`,
  });
}

http.createServer(linear).listen(LINEAR_PORT, "127.0.0.1");
http
  .createServer(github)
  .listen(GITHUB_PORT, "127.0.0.1", () =>
    console.log(
      `fake Linear on :${LINEAR_PORT}, fake GitHub on :${GITHUB_PORT}`,
    ),
  );
