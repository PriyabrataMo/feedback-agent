import { readFileSync, rmSync } from "node:fs";
import { type Query, usage } from "./client";
import { configFile, saveConfig } from "./config";
import { doctor, showDoctor } from "./doctor";
import { init, showInit, showSnippet, snippet } from "./init";
import { login, showMe } from "./login";
import type { Row } from "./output";
import { type Ctx, type Flag, csv, f, str, strs } from "./types";

export type { Args, Ctx, Flag, Io, Vals } from "./types";
export { str } from "./types";

type Base = {
  /** Command words, then <positional names>: "keys revoke <project> <key>". */
  usage: string;
  about: string;
  flags?: Record<string, Flag>;
  /** Sends a fresh Idempotency-Key, so a retried create cannot duplicate. */
  create?: boolean;
  destructive?: boolean | ((c: Ctx) => boolean);
  /** Adds --limit, --cursor and --all. */
  paged?: boolean;
  /** A PATCH that needs at least one field. */
  partial?: boolean;
  /** The list key in the answer, rendered as a table with `cols` (header -> dotted path). */
  items?: string;
  cols?: Record<string, string>;
  note?: string | ((data: unknown) => string | undefined);
  show?: (data: unknown, c: Ctx) => string;
  /** The exit code for an answer that is not an error (doctor: 1 when a check failed). Default 0. */
  exit?: (data: unknown) => number;
};
type Http = {
  method: string | ((c: Ctx) => string);
  /** {org} and {<positional name>} are filled in. */
  url: string | ((c: Ctx) => string);
  query?: (c: Ctx) => Query;
  body?: (c: Ctx) => unknown;
};
type Local = { run: (c: Ctx) => Promise<unknown> };
export type Def = Base & (Http | Local);
export type Cmd = Def & { words: string[]; args: string[] };
export type HttpCmd = Cmd & Http;

// --- helpers --------------------------------------------------------------------------------


function bool(x: unknown, flag: string) {
  if (x === undefined) return undefined;
  if (x !== "true" && x !== "false")
    throw usage(`--${flag} must be true or false`);
  return x === "true";
}

/** --paused true|false is the API's status "paused" | "active". */
function paused(x: unknown) {
  const b = bool(x, "paused");
  return b === undefined ? undefined : b ? "paused" : "active";
}

function limits(x: unknown) {
  return strs(x)?.reduce<Record<string, number>>((all, pair) => {
    const [name, n = ""] = pair.split("=");
    if (!name || !/^\d+$/.test(n))
      throw usage(`--limit expects name=number, got '${pair}'`);
    return { ...all, [name]: Number(n) };
  }, {});
}


export const PAGE: Record<string, Flag> = {
  limit: f("Page size", "n"),
  cursor: f("Continue from a nextCursor", "cursor"),
  all: f("Follow nextCursor to the end and merge the pages", "", {
    bool: true,
  }),
};

// --- logout ---------------------------------------------------------------------------------

async function logout({ io, file }: Ctx) {
  if (file.apiUrl) saveConfig(io.env, { apiUrl: file.apiUrl });
  else rmSync(configFile(io.env), { force: true });
  return { ok: true, loggedOut: Boolean(file.token) };
}

// --- the table ------------------------------------------------------------------------------

const O = "/orgs/{org}";
const P = `${O}/projects/{project}`;
const I = `${P}/integrations`;
const C = `${O}/connections`;
const SECRET = "The signing secret is shown only once. Store it now.";

type Extra = Omit<Partial<Base>, "usage" | "about"> &
  Pick<Partial<Http>, "query" | "body">;
const route =
  (method: string) =>
  (sig: string, about: string, url: string, extra: Extra = {}): Def => ({
    usage: sig,
    about,
    method,
    url,
    ...extra,
  });
const GET = route("GET");
const POST = route("POST");
const PATCH = route("PATCH");
const DELETE = route("DELETE");

const DEFS: Def[] = [
  {
    usage: "login",
    about:
      "Sign in from the browser (a one-time code you approve in the dashboard), or save a token you paste",
    flags: {
      scopes: f(
        "What the new token may do: read-only (default), developer, full, or scope names separated by commas",
        "scopes",
      ),
      name: f("Name of the new token (default: showbug CLI on <this host>)", "name"),
      "expires-days": f("Days until the new token expires, 1-365 (default 30)", "n"),
      "no-browser": f("Print the link instead of opening a browser", "", { bool: true }),
      paste: f("Paste a token instead (asked without echo)", "", { bool: true }),
      stdin: f("Read the token from the first line of stdin", "", { bool: true }),
    },
    run: login,
    show: (d, c) => `${showMe(d)}\nsaved: ${configFile(c.io.env)}`,
  },
  {
    usage: "logout",
    about: "Delete the saved token",
    run: logout,
    show: (d) => ((d as Row).loggedOut ? "logged out" : "no saved token"),
  },
  GET(
    "whoami",
    "Show the user, organisation, scopes and expiry of the token",
    "/me",
    {
      show: showMe,
    },
  ),

  {
    usage: "init",
    about:
      "Install Showbug in the app in this folder: detect the framework, pick or create a project, allow localhost, add the script",
    flags: {
      dir: f("The app's folder (default: this one)", "path"),
      framework: f("Skip detection: next-app, next-pages, react or html", "name"),
      project: f("Project id or name (default: the package name; created when missing)", "project"),
      origin: f("Also allow this origin, e.g. https://app.example.com; repeatable", "url", {
        multi: true,
      }),
      yes: f("Apply without asking (and replace a different key in .env.local)", "", {
        bool: true,
      }),
      "dry-run": f("Show what would change and change nothing", "", { bool: true }),
      "no-browser": f("If a sign-in is needed, print the link instead of opening a browser", "", {
        bool: true,
      }),
    },
    run: init,
    show: showInit,
  },
  {
    usage: "doctor",
    about:
      "Check the setup: config, token, API, organisation, and with --project its keys and origins; prints a fix for each problem",
    flags: {
      project: f("Also check this project's keys and allowed origins (id or name)", "project"),
      url: f("Also check this page: it loads, carries a live key, and its origin is allowed", "url"),
    },
    run: doctor,
    show: showDoctor,
    exit: (d) => ((d as Row).ok === true ? 0 : 1),
  },
  {
    usage: "snippet <project>",
    about: "Print the script tag that installs the widget (project id or name)",
    flags: {
      framework: f("html (default), next-app or react", "name"),
    },
    run: snippet,
    show: showSnippet,
  },

  GET("projects list", "List projects", `${O}/projects`, {
    items: "projects",
    cols: {
      ID: "id",
      NAME: "name",
      STATUS: "status",
      ORIGINS: "allowedOrigins",
    },
  }),
  GET("projects get <project>", "Show a project and its keys", P),
  POST(
    "projects create <name>",
    "Create a project (it comes with a Default key)",
    `${O}/projects`,
    {
      create: true,
      flags: {
        origin: f("Allowed origin, repeatable", "url", { multi: true }),
      },
      body: ({ a, v }) => ({ name: a.name, allowedOrigins: strs(v.origin) }),
    },
  ),
  PATCH(
    "projects update <project>",
    "Change a project; only the flags you pass change",
    P,
    {
      partial: true,
      flags: {
        name: f("New name", "name"),
        status: f("active or suspended", "status"),
        "review-required": f("Hold tickets for review: true or false", "bool"),
        limit: f(
          "Limit override, repeatable (max_session_seconds, max_sessions_per_hour, max_sessions_per_month, max_sessions_per_ip_hour)",
          "name=n",
          { multi: true },
        ),
      },
      body: ({ v }) => ({
        name: str(v.name),
        status: str(v.status),
        reviewRequired: bool(v["review-required"], "review-required"),
        limits: limits(v.limit),
      }),
    },
  ),

  GET("keys list <project>", "List a project's SDK keys", `${P}/keys`, {
    items: "keys",
    cols: {
      ID: "id",
      "PUBLIC KEY": "publicKey",
      LABEL: "label",
      STATUS: "status",
      CREATED: "createdAt",
    },
  }),
  POST("keys create <project>", "Create an SDK key", `${P}/keys`, {
    create: true,
    flags: { label: f("Label shown in the dashboard", "label") },
    body: ({ v }) => ({ label: str(v.label) }),
  }),
  DELETE(
    "keys revoke <project> <key>",
    "Revoke an SDK key; widgets using it stop within 30 seconds",
    `${P}/keys/{key}`,
    {
      destructive: true,
    },
  ),

  GET(
    "origins list <project>",
    "List the origins allowed to use the project's keys",
    `${P}/origins`,
    {
      items: "origins",
    },
  ),
  POST(
    "origins add <project> <origin>",
    "Allow an origin (scheme://host[:port])",
    `${P}/origins`,
    {
      body: ({ a }) => ({ origin: a.origin }),
      items: "origins",
    },
  ),
  DELETE(
    "origins remove <project> <origin>",
    "Stop allowing an origin",
    `${P}/origins`,
    {
      destructive: true,
      query: ({ a }) => ({ origin: a.origin }),
      items: "origins",
    },
  ),

  GET("integrations list <project>", "List a project's integrations", I, {
    items: "destinations",
    cols: {
      ID: "id",
      KIND: "kind",
      STATUS: "status",
      ACCOUNT: "account.name",
      TARGET: "config.url|config.repo|config.team_name",
    },
  }),
  POST(
    "integrations add-webhook <project>",
    "Send signed events to a URL",
    `${I}/webhook`,
    {
      create: true,
      note: SECRET,
      flags: {
        url: f("Receiving https URL", "url", { required: true }),
        events: f(
          "Comma-separated: session.completed, ticket.created (default both)",
          "list",
        ),
      },
      body: ({ v }) => ({ url: str(v.url), events: csv(v.events) }),
    },
  ),
  POST(
    "integrations add-linear <project>",
    "Send the project's reports to a Linear team, through a connection",
    I,
    {
      create: true,
      flags: {
        connection: f("Linear connection id (connections list)", "id", {
          required: true,
        }),
        "team-id": f(
          "Linear team id; without it the integration waits in setup",
          "id",
        ),
        "team-name": f("Linear team name", "name"),
        "label-ids": f("Linear label ids, comma-separated", "list"),
        "linear-project-id": f("Linear project id", "id"),
      },
      body: ({ v }) => ({
        kind: "linear",
        connectionId: str(v.connection),
        teamId: str(v["team-id"]),
        teamName: str(v["team-name"]),
        labelIds: csv(v["label-ids"]),
        linearProjectId: str(v["linear-project-id"]),
      }),
    },
  ),
  POST(
    "integrations add-github <project>",
    "Send the project's reports to a GitHub repository, through a connection",
    I,
    {
      create: true,
      flags: {
        connection: f("GitHub connection id (connections list)", "id", {
          required: true,
        }),
        repo: f(
          "GitHub repository, owner/name; without it the integration waits in setup",
          "repo",
        ),
        labels: f("GitHub labels, comma-separated", "list"),
      },
      body: ({ v }) => ({
        kind: "github",
        connectionId: str(v.connection),
        repo: str(v.repo),
        labels: csv(v.labels),
      }),
    },
  ),
  PATCH(
    "integrations update <project> <integration>",
    "Change an integration; only the flags you pass change",
    `${I}/{integration}`,
    {
      partial: true,
      flags: {
        paused: f("Pause or resume deliveries: true or false", "bool"),
        url: f("Webhook URL", "url"),
        events: f("Webhook events, comma-separated", "list"),
        "team-id": f("Linear team id", "id"),
        "team-name": f("Linear team name", "name"),
        "label-ids": f("Linear label ids, comma-separated", "list"),
        "linear-project-id": f("Linear project id ('' to clear)", "id"),
        repo: f("GitHub repository, owner/name", "repo"),
        labels: f("GitHub labels, comma-separated", "list"),
      },
      body: ({ v }) => ({
        status: paused(v.paused),
        url: str(v.url),
        events: csv(v.events),
        teamId: str(v["team-id"]),
        teamName: str(v["team-name"]),
        labelIds: csv(v["label-ids"]),
        linearProjectId: str(v["linear-project-id"]),
        repo: str(v.repo),
        labels: csv(v.labels),
      }),
    },
  ),
  POST(
    "integrations test <project> <integration>",
    "Send a test delivery or check the credentials",
    `${I}/{integration}/test`,
  ),
  POST(
    "integrations rotate-secret <project> <integration>",
    "New webhook signing secret (the old one works 24 hours more)",
    `${I}/{integration}/rotate-secret`,
    {
      destructive: true,
      note: SECRET,
    },
  ),
  DELETE(
    "integrations remove <project> <integration>",
    "Remove an integration and cancel its pending deliveries",
    `${I}/{integration}`,
    {
      destructive: true,
    },
  ),

  GET(
    "connections list",
    "List the organisation's Linear and GitHub connections",
    C,
    {
      items: "connections",
      cols: {
        ID: "id",
        KIND: "kind",
        AUTH: "auth",
        STATUS: "status",
        ACCOUNT: "account.name",
      },
    },
  ),
  POST(
    "connections connect-linear",
    "Connect the organisation to Linear with an API key",
    `${C}/linear/api-key`,
    {
      create: true,
      flags: { "api-key": f("Linear API key", "key", { required: true }) },
      body: ({ v }) => ({ apiKey: str(v["api-key"]) }),
    },
  ),
  POST(
    "connections connect-github",
    "Connect the organisation to GitHub with a token that can create issues",
    `${C}/github/pat`,
    {
      create: true,
      flags: {
        "github-token": f("GitHub token (not the Showbug token)", "token", {
          required: true,
        }),
      },
      body: ({ v }) => ({ token: str(v["github-token"]) }),
    },
  ),
  GET(
    "connections options <connection>",
    "List what a connection can target: Linear teams and labels, or GitHub repositories and labels",
    `${C}/{connection}/options`,
    {
      flags: {
        team: f("Linear: also list this team's labels", "id"),
        repo: f("GitHub: also list this repository's labels", "owner/name"),
      },
      query: ({ v }) => ({ team: str(v.team), repo: str(v.repo) }),
    },
  ),
  POST(
    "connections test <connection>",
    "Check a connection's credentials with the provider",
    `${C}/{connection}/test`,
  ),
  DELETE(
    "connections remove <connection>",
    "Disconnect, and remove every integration that sends through it",
    `${C}/{connection}`,
    { destructive: true },
  ),

  GET(
    "deliveries list <project>",
    "List integration deliveries, newest first",
    `${I}/deliveries`,
    {
      paged: true,
      items: "deliveries",
      cols: {
        ID: "id",
        EVENT: "event",
        STATUS: "status",
        TRIES: "attempts",
        DESTINATION: "destinationId",
        SESSION: "sessionId",
        CREATED: "createdAt",
      },
      flags: {
        status: f("pending, running, succeeded, dead or cancelled", "status"),
        destination: f("Only this integration id", "id"),
        session: f("Only this session id", "id"),
      },
      query: ({ v }) => ({
        status: str(v.status),
        destination: str(v.destination),
        session: str(v.session),
      }),
    },
  ),
  POST(
    "deliveries retry <project> <delivery>",
    "Queue a dead delivery again",
    `${I}/deliveries/{delivery}/retry`,
  ),

  GET(
    "sessions list",
    "List recorded sessions, newest first",
    `${O}/sessions`,
    {
      paged: true,
      items: "sessions",
      cols: {
        ID: "id",
        PROJECT: "projectId",
        STATUS: "status",
        TICKET: "ticketStatus",
        STARTED: "startedAt",
        URL: "url",
      },
      flags: {
        project: f("Only this project id", "id"),
        status: f("active, ended or abandoned", "status"),
      },
      query: ({ v }) => ({ project: str(v.project), status: str(v.status) }),
    },
  ),
  GET(
    "sessions get <session>",
    "Show one session with its transcript and ticket state",
    `${O}/sessions/{session}`,
  ),
  POST(
    "sessions retry-tickets <session>",
    "Queue the session's failed ticket deliveries again",
    `${O}/sessions/{session}/ticket/retry`,
  ),

  GET("members list", "List members", `${O}/members`, {
    items: "members",
    cols: {
      USER: "userId",
      EMAIL: "email",
      NAME: "name",
      ROLE: "role",
      JOINED: "joinedAt",
    },
  }),
  PATCH(
    "members role <user> <role>",
    "Change a member's role (viewer, member, admin or owner)",
    `${O}/members/{user}`,
    {
      body: ({ a }) => ({ role: a.role }),
    },
  ),
  DELETE("members remove <user>", "Remove a member", `${O}/members/{user}`, {
    destructive: true,
  }),

  GET("invites list", "List pending invites", `${O}/invites`, {
    items: "invites",
    cols: { ID: "id", EMAIL: "email", ROLE: "role", EXPIRES: "expiresAt" },
  }),
  POST("invites create <email>", "Invite someone by email", `${O}/invites`, {
    create: true,
    note: "The invite link (url) is shown only once.",
    flags: {
      role: f("viewer, member, admin or owner", "role", { required: true }),
    },
    body: ({ a, v }) => ({ email: a.email, role: str(v.role) }),
  }),
  POST(
    "invites resend <invite>",
    "Email an invite again (the old link stops working)",
    `${O}/invites/{invite}/resend`,
    { create: true, note: "The new invite link (url) is shown only once." },
  ),
  DELETE(
    "invites revoke <invite>",
    "Revoke a pending invite",
    `${O}/invites/{invite}`,
    {
      destructive: true,
    },
  ),

  GET("audit", "Show the audit log, newest first", `${O}/audit`, {
    paged: true,
    items: "events",
    cols: {
      AT: "at",
      ACTOR: "actor.id",
      VIA: "via.id",
      ACTION: "action",
      TARGET: "target",
    },
  }),
  GET("usage", "Show the plan and a month's usage, per project (owners and admins)", `${O}/usage`, {
    flags: { period: f("A month in UTC (default: this month)", "YYYY-MM") },
    query: ({ v }) => ({ period: str(v.period) }),
    items: "byProject",
    cols: {
      PROJECT: "name",
      REPORTS: "reports",
      SESSIONS: "sessions",
      VOICE_S: "voiceSeconds",
      STORAGE_B: "storageBytes",
      DELIVERIES: "deliveries",
    },
    note: (data) => {
      const u = data as {
        period?: string;
        plan?: { name?: string };
        meters?: { reports?: { used?: number; included?: number | null } };
        percent?: number | null;
      };
      const r = u.meters?.reports;
      if (!u.period || !r) return undefined;
      const of = r.included == null ? "" : ` of ${r.included}`;
      const pct = u.percent == null ? "" : ` (${u.percent}%)`;
      return `${u.period}: ${u.plan?.name ?? "?"} plan, ${r.used ?? 0}${of} reports${pct}. Nothing is refused past the plan.`;
    },
  }),
  GET("org get", "Show the organisation", O),
  PATCH("org rename <name>", "Rename the organisation", O, {
    body: ({ a }) => ({ name: a.name }),
  }),

  {
    usage: "api <method> <path>",
    about:
      "Call any endpoint, e.g. api GET /orgs/{org}/projects (paths sit under /api/v1)",
    flags: { data: f("JSON body: a literal, @file, or - for stdin", "json") },
    method: ({ a }) => {
      const m = a.method.toUpperCase();
      if (!/^(GET|POST|PUT|PATCH|DELETE)$/.test(m))
        throw usage(`unsupported method '${a.method}'`);
      return m;
    },
    url: ({ a }) => {
      if (!a.path.startsWith("/")) throw usage("the path must start with /");
      return a.path;
    },
    destructive: ({ a }) => a.method.toUpperCase() === "DELETE",
    body: async ({ v, io }) => {
      const d = str(v.data);
      if (d === undefined) return undefined;
      const text =
        d === "-"
          ? await io.readStdin()
          : d.startsWith("@")
            ? readFileSync(d.slice(1), "utf8")
            : d;
      try {
        return JSON.parse(text);
      } catch {
        throw usage("--data is not valid JSON");
      }
    },
    show: (d) => JSON.stringify(d, null, 2),
  },
];

export const commands: Cmd[] = DEFS.map((d) => ({
  ...d,
  words: d.usage.split(" ").filter((w) => !w.startsWith("<")),
  args: [...d.usage.matchAll(/<(\w+)>/g)].map((m) => m[1]),
}));
