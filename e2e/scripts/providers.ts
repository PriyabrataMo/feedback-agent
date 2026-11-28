/**
 * A fake Linear (GraphQL) and a fake GitHub (REST), on fixed ports, for the API to create issues in. One process serves
 * every parallel test: all of its state is kept per credential, and each test brings credentials of its own, so
 * nothing one test does reaches another. Only what Showbug calls is answered.
 *
 *   a Linear key `lin_api_<name>` is the workspace `<name>`; a GitHub token `github_pat_<name>` is the user `<name>`.
 *   Anything containing `revoked` is refused with 401.
 *   POST /__fail      {credential, status, times}  answer the next `times` issue creations with `status` (and `Retry-After: 1`)
 *   POST /__hold      {credential, hold}           while `hold` is true, issue creations wait (unanswered) until it is false
 *   GET  /__issues?credential=...                  the issues created with that credential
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
};
const issues = new Map<string, Issue[]>();
const failing = new Map<string, { status: number; times: number }>();
const holds = new Map<string, { until: Promise<void>; release: () => void }>();

/** Resolves once no hold is set for this credential. */
const held = (credential: string) => holds.get(credential)?.until;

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

/** A scripted failure for this credential's next issue creation, if one is set. */
function failure(credential: string, response: http.ServerResponse) {
  const next = failing.get(credential);
  if (!next || next.times <= 0) return false;
  next.times -= 1;
  send(
    response,
    next.status,
    { message: "scripted failure" },
    { "retry-after": "1" },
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
    const { credential, status, times } = JSON.parse(await read(request));
    failing.set(credential, { status, times });
    return (send(response, 204, undefined), true);
  }
  if (url.pathname === "/__hold" && request.method === "POST") {
    const { credential, hold } = JSON.parse(await read(request));
    holds.get(credential)?.release();
    holds.delete(credential);
    if (hold) {
      let release = () => {};
      const until = new Promise<void>((resolve) => (release = resolve));
      holds.set(credential, { until, release });
    }
    return (send(response, 204, undefined), true);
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

async function linear(
  request: http.IncomingMessage,
  response: http.ServerResponse,
) {
  if (await control(request, response)) return;
  const credential = String(request.headers.authorization ?? "").replace(
    /^Bearer /,
    "",
  );
  if (!credential.startsWith("lin_api_") || credential.includes("revoked"))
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

async function github(
  request: http.IncomingMessage,
  response: http.ServerResponse,
) {
  if (await control(request, response)) return;
  const url = new URL(request.url ?? "/", "http://fake");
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
  if (url.pathname === "/user/repos")
    return send(response, 200, [
      { id: 11, full_name: `${user}/shop`, has_issues: true },
      { id: 12, full_name: `${user}/api`, has_issues: true },
    ]);
  const repo = /^\/repos\/([^/]+\/[^/]+)\/(labels|issues)$/.exec(url.pathname);
  if (!repo) return send(response, 404, { message: "Not Found" });
  if (repo[2] === "labels")
    return send(response, 200, [{ name: "bug" }, { name: "showbug" }]);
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
