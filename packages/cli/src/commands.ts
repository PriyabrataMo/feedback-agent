import { readFileSync, rmSync } from "node:fs";
import { CliError, type Query, usage } from "./client";
import { configFile, saveConfig } from "./config";
import { doctor, showDoctor } from "./doctor";
import { init, showInit } from "./init";
import { login, showMe } from "./login";
import { type Row, isRow, list } from "./output";
import { HANDOFF, checkHandOff, handOff } from "./secrets";
import { downloadSession, openSession, size, window } from "./sessions";
import { type Ctx, type Flag, csv, f, str, strs } from "./types";

export type { Args, Ctx, Flag, Io, Vals } from "./types";
export { str };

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
  /** Adds --wait and --timeout: poll a list until it has something in it. */
  waits?: boolean;
  /** A PATCH that needs at least one field. */
  partial?: boolean;
  /** The list key in the answer, rendered as a table with `cols` (header -> dotted path). */
  items?: string;
  cols?: Record<string, string>;
  /** Printed after the answer (not with --json). */
  note?: string | ((data: unknown) => string | undefined);
  show?: (data: unknown, c: Ctx) => string;
  /** Usage mistakes, found before anything is asked or sent. */
  check?: (c: Ctx) => void;
  /** Between the API's answer and what is printed (a secret goes to a file here). */
  after?: (data: unknown, c: Ctx) => unknown;
  /** The exit code for an answer that was printed (default 0). */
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

const sw = (help: string) => f(help, "", { bool: true });

export const PAGE: Record<string, Flag> = {
  limit: f("Page size", "n"),
  cursor: f("Continue from a nextCursor", "cursor"),
  all: sw("Follow nextCursor to the end and merge the pages"),
};

export const WAIT: Record<string, Flag> = {
  wait: sw("Keep asking until something shows up (or --timeout)"),
  timeout: f("With --wait: give up after this many seconds (default 120)", "s"),
};

// --- the table ------------------------------------------------------------------------------

const O = "/orgs/{org}";
const P = `${O}/projects/{project}`;
const I = `${P}/integrations`;
const C = `${O}/connections`;
const secretNote = (d: unknown) =>
  isRow(d) && d.secret
    ? "Store this secret now: it is shown only once."
    : undefined;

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

const SESSION_COLS = {
  ID: "id",
  PROJECT: "projectId",
  STATUS: "status",
  SEVERITY: "severity",
  TITLE: "title",
  TICKET: "ticketStatus",
  STARTED: "startedAt",
  URL: "url",
};

const OPTIONS: Record<string, Flag> = {
  team: f("Linear: the team whose labels to list", "id"),
  repo: f("GitHub: owner/name, to list its labels", "owner/name"),
};
const optionQuery = ({ v }: Ctx): Query => ({
  team: str(v.team),
  repo: str(v.repo),
});

const DEFS: Def[] = [
  {
    usage: "login",
    about:
      "Sign in: approve in your browser (device code), or paste a token (--token, SHOWBUG_TOKEN, --stdin)",
    flags: {
      scopes: f(
        "What the token may do: read-only (default), developer, full, or scope names separated by commas",
        "scopes",
      ),
      name: f("Name shown when you approve the sign-in", "name"),
      "expires-days": f("How long the token lasts, 1 to 365 (default 30)", "days"),
      "no-browser": sw("Print the sign-in link, do not open the browser"),
      stdin: sw("Read a token from the first line of stdin instead of using the browser"),
    },
    run: login,
    show: (d, c) => `${showMe(d)}\nsaved: ${configFile(c.io.env)}`,
  },
  {
    usage: "logout",
    about: "Delete the saved token",
    run: async ({ io, file }) => {
      if (file.apiUrl) saveConfig(io.env, { apiUrl: file.apiUrl });
      else rmSync(configFile(io.env), { force: true });
      return { ok: true, loggedOut: Boolean(file.token) };
    },
    show: (d) => ((d as Row).loggedOut ? "logged out" : "no saved token"),
  },
  GET(
    "whoami",
    "Show the user, organisation, scopes, expiry and links of the token",
    "/me",
    { show: showMe },
  ),

  GET(
    "snippet <project>",
    "Print the code that installs Showbug in a project's app",
    `${P}/install`,
    {
      flags: {
        framework: f("html (default), next-app or react", "name"),
        key: f("SDK key id (default: the oldest active key)", "id"),
      },
      query: ({ v }) => ({ framework: str(v.framework), key: str(v.key) }),
      show: (d) =>
        isRow(d) && typeof d.snippet === "string"
          ? d.snippet
          : JSON.stringify(d, null, 2),
    },
  ),
  {
    usage: "init",
    about:
      "Install Showbug in the app in this folder: find the framework, create or pick a project, allow the origins, add the script",
    flags: {
      project: f("Project id or name (default: from package.json, else the folder name)", "id|name"),
      origin: f(
        "Another origin that may report, repeatable (http://localhost:<port> is always allowed)",
        "url",
        { multi: true },
      ),
      framework: f("next-app, next-pages, react or html (default: detected)", "name"),
      "dry-run": sw("Show what would change and change nothing"),
      dir: f("The app's folder (default: here)", "path"),
      "no-browser": sw("If it has to sign in, print the link and do not open the browser"),
    },
    run: init,
    show: (d) => showInit(d),
  },
  {
    usage: "doctor <project>",
    about:
      "Check that Showbug is installed on a page and allowed there (--url), or that the project is ready",
    flags: { url: f("The page to check, such as http://localhost:3000/", "url") },
    run: doctor,
    show: showDoctor,
    exit: (d) => ((d as Row).ok === true ? 0 : 1),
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
    "Revoke an SDK key; widgets using it stop at once",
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
    "connections add-linear",
    "Connect Linear for the whole organisation with an API key",
    `${C}/linear/api-key`,
    {
      create: true,
      flags: { "api-key": f("Linear API key", "key", { required: true }) },
      body: ({ v }) => ({ apiKey: str(v["api-key"]) }),
    },
  ),
  POST(
    "connections add-github",
    "Connect GitHub for the whole organisation with a fine-grained token",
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
    { flags: OPTIONS, query: optionQuery },
  ),
  POST(
    "connections test <connection>",
    "Check a connection's stored credentials with the provider",
    `${C}/{connection}/test`,
  ),
  DELETE(
    "connections remove <connection>",
    "Disconnect, and remove every project's integration that sends through it",
    `${C}/{connection}`,
    { destructive: true },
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
    "integrations add-linear <project>",
    "Send a project's reports to a Linear team, through a connection",
    I,
    {
      create: true,
      flags: {
        connection: f("The connection to send through (showbug connections list)", "id", {
          required: true,
        }),
        "team-id": f("Linear team id (showbug connections options <connection>)", "id"),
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
    "Send a project's reports to a GitHub repository, through a connection",
    I,
    {
      create: true,
      flags: {
        connection: f("The connection to send through (showbug connections list)", "id", {
          required: true,
        }),
        repo: f("Repository, owner/name (showbug connections options <connection>)", "owner/name"),
        "repo-id": f("GitHub's id of the repository", "id"),
        labels: f("Labels to add, comma-separated", "list"),
      },
      body: ({ v }) => ({
        kind: "github",
        connectionId: str(v.connection),
        repo: str(v.repo),
        repoId: str(v["repo-id"]),
        labels: csv(v.labels),
      }),
    },
  ),
  POST(
    "integrations add-webhook <project>",
    "Send signed events to a URL",
    `${I}/webhook`,
    {
      create: true,
      note: secretNote,
      check: checkHandOff,
      after: handOff,
      flags: {
        url: f("Receiving https URL", "url", { required: true }),
        events: f(
          "Comma-separated: session.completed, ticket.created (default both)",
          "list",
        ),
        ...HANDOFF,
      },
      body: ({ v }) => ({ url: str(v.url), events: csv(v.events) }),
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
        "repo-id": f("GitHub's id of the repository", "id"),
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
        repoId: str(v["repo-id"]),
        labels: csv(v.labels),
      }),
    },
  ),
  {
    usage: "integrations options <project> <integration>",
    about:
      "List what an integration can target: Linear teams and labels, or GitHub repositories and labels",
    flags: OPTIONS,
    run: async (c) => {
      const org = await c.org();
      const { destinations = [] } = (await c.client(
        "GET",
        `/orgs/${org}/projects/${c.a.project}/integrations`,
      )) as { destinations?: Row[] };
      const found = destinations.find((d) => d.id === c.a.integration);
      if (!found)
        throw new CliError(
          "not_found",
          `no integration ${c.a.integration} in this project`,
          1,
        );
      const id = isRow(found.connection) ? found.connection.id : undefined;
      if (typeof id !== "string")
        throw usage(`a ${found.kind} integration has no teams or repositories to pick from`);
      return c.client("GET", `/orgs/${org}/connections/${id}/options`, {
        query: optionQuery(c),
      });
    },
  },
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
      note: secretNote,
      check: checkHandOff,
      after: handOff,
      flags: HANDOFF,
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
    "List recorded sessions, newest first (a summary of each; --full for the transcripts too)",
    `${O}/sessions`,
    {
      paged: true,
      waits: true,
      items: "sessions",
      cols: SESSION_COLS,
      flags: {
        project: f("Only this project id", "id"),
        status: f("active, ended or abandoned", "status"),
        q: f("Only sessions whose page, summary, reporter or id contains this text", "text"),
        since: f("Only sessions started within this long ago: 30s, 10m, 2h, 1d, 1w (or a date)", "age"),
        from: f("Only sessions started at or after this time (ISO 8601)", "time"),
        to: f("Only sessions started before this time (ISO 8601)", "time"),
        order: f("desc (default, newest first) or asc", "order"),
        full: sw("Everything, transcripts and context included (default: a summary)"),
        fields: f("Only these fields, comma-separated (default: a summary)", "list"),
      },
      query: (c) => {
        const fields = str(c.v.fields);
        return {
          project: str(c.v.project),
          status: str(c.v.status),
          q: str(c.v.q),
          ...window(c),
          order: str(c.v.order),
          ...(fields
            ? { fields }
            : { view: c.v.full === true ? "full" : "summary" }),
        };
      },
      // Named fields make their own columns.
      show: (d, c) =>
        list(d as Row, "sessions", str(c.v.fields) ? undefined : SESSION_COLS),
    },
  ),
  GET(
    "sessions get <session>",
    "Show one session with its transcript and ticket state",
    `${O}/sessions/{session}`,
  ),
  {
    usage: "sessions open <session>",
    about: "Print the dashboard link to a session",
    flags: { open: sw("Also open it in the browser") },
    run: openSession,
    show: (d) => String((d as Row).url),
  },
  {
    usage: "sessions download <session>",
    about: "Save a session's screen recording and page-replay events as files",
    flags: {
      video: sw("The screen recording"),
      events: sw("The page-replay events (JSON)"),
      out: f("A file, or a folder (needed for both); default: here", "path"),
    },
    run: downloadSession,
    show: (d) =>
      ((d as { files: Row[] }).files)
        .map((x) => `saved ${x.kind}: ${x.path} (${size(Number(x.bytes))})`)
        .join("\n"),
  },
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
    "Change a member's role: viewer, member or admin (a token cannot make an owner)",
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
      role: f("viewer, member or admin (a token cannot invite an owner)", "role", {
        required: true,
      }),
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

  GET("tokens list", "List the organisation's API tokens: scopes and expiry, never the secrets", `${O}/tokens`, {
    items: "tokens",
    cols: {
      ID: "id",
      NAME: "name",
      STATUS: "status",
      EXPIRES: "expiresAt",
      "LAST USED": "lastUsedAt",
      SCOPES: "scopes",
    },
  }),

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
