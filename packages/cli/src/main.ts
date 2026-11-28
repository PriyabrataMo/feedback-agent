import { randomUUID } from "node:crypto";
import { parseArgs } from "node:util";
import pkg from "../package.json";
import {
  CliError,
  type Client,
  type Fetcher,
  type Query,
  createClient,
  createFetcher,
  usage,
} from "./client";
import {
  type Cmd,
  type HttpCmd,
  PAGE,
  WAIT,
  commands,
} from "./commands";
import {
  DEFAULT_API_URL,
  loadConfig,
  needToken,
  saveConfig,
  settings,
} from "./config";
import { type Row, isRow, kv, list, redact } from "./output";
import { pause, timeout } from "./sessions";
import {
  type Args,
  type Ctx,
  type Flag,
  type Io,
  type Vals,
  str,
} from "./types";

type Opt = { type: "string" | "boolean"; short?: string; multiple?: boolean };
const GLOBAL: Record<string, Opt> = {
  json: { type: "boolean" },
  yes: { type: "boolean", short: "y" },
  help: { type: "boolean", short: "h" },
  version: { type: "boolean", short: "v" },
  org: { type: "string" },
  "api-url": { type: "string" },
  "allow-insecure": { type: "boolean" },
  token: { type: "string" },
  "idempotency-key": { type: "string" },
};

// --- help, generated from the command table --------------------------------------------------

const GLOBAL_HELP = [
  ["--json", "Machine output: the API's JSON body (errors as JSON on stderr)"],
  ["--org <id>", "Organisation (default: the token's only organisation)"],
  ["--api-url <url>", `API base URL (default ${DEFAULT_API_URL})`],
  [
    "--allow-insecure",
    "Allow plain http:// to a host that is not this machine (SHOWBUG_ALLOW_INSECURE=1)",
  ],
  [
    "--token <sbp_...>",
    "API token (default: SHOWBUG_TOKEN, then the saved login)",
  ],
  ["--yes, -y", "Skip the confirmation of destructive commands"],
  [
    "--idempotency-key <key>",
    "Idempotency-Key for creates (default: a fresh UUID)",
  ],
  ["--help, -h", "Show help for the command"],
  ["--version, -v", "Show the version"],
];

const aligned = (rows: string[][]) => {
  const w = Math.max(...rows.map(([l]) => l.length));
  return rows.map(([l, r]) => `  ${l.padEnd(w)}  ${r}`).join("\n");
};

const flagsOf = (c: Cmd): Record<string, Flag> => ({
  ...(c.paged ? PAGE : {}),
  ...(c.waits ? WAIT : {}),
  ...c.flags,
});

const topHelp = () =>
  [
    "showbug: manage a Showbug account from a terminal or an AI agent",
    "",
    "Usage: showbug <command> [subcommand] [args] [flags]",
    "",
    "Commands:",
    aligned(commands.map((c) => [c.words.join(" "), c.about])),
    "",
    "Global flags:",
    aligned(GLOBAL_HELP),
    "",
    "Environment: SHOWBUG_TOKEN, SHOWBUG_API_URL, SHOWBUG_ORG, SHOWBUG_ALLOW_INSECURE",
    "Config file: $XDG_CONFIG_HOME/showbug/config.json (default ~/.config/showbug/config.json)",
    "Exit codes: 0 ok, 1 API error, 2 usage error, 3 auth error (401/403, no token), 4 network error",
    "",
    "Run 'showbug <command> --help' for the arguments and flags of one command.",
  ].join("\n");

const groupHelp = (group: Cmd[]) =>
  [
    `Usage: showbug ${group[0].words[0]} <command>`,
    "",
    aligned(group.map((c) => [c.usage, c.about])),
  ].join("\n");

const cmdHelp = (c: Cmd) => {
  const flags = Object.entries(flagsOf(c)).map(([k, x]) => [
    `--${k}${x.bool ? "" : ` <${x.arg}>`}`,
    x.help + (x.required ? " (required)" : ""),
  ]);
  return [
    `Usage: showbug ${c.usage}${flags.length ? " [flags]" : ""}`,
    "",
    c.about,
    ...(c.destructive ? ["Destructive: asks first, or pass --yes."] : []),
    ...(flags.length ? ["", "Flags:", aligned(flags)] : []),
    "",
    "Global flags:",
    aligned(GLOBAL_HELP),
  ].join("\n");
};

// --- errors, said so that the next step is clear -------------------------------------------------

const allowed = (x: unknown) =>
  Array.isArray(x)
    ? x.join(", ")
    : isRow(x)
      ? Object.entries(x)
          .map(([k, v]) => `${k} ${v}`)
          .join(", ")
      : String(x);

/** The API's `field`, `allowed` and `requiredScope` (when it sent them) under the message. */
function failure(err: CliError, json: boolean) {
  if (json)
    return `${JSON.stringify({ error: { ...err.body, code: err.code, message: err.message, status: err.status } })}\n`;
  const b = err.body as Row;
  const more = [
    typeof b.field === "string" && `  field: ${b.field}`,
    b.allowed !== undefined && `  allowed: ${allowed(b.allowed)}`,
    typeof b.requiredScope === "string" &&
      `  needs the ${b.requiredScope} scope: make a token that has it (showbug login --scopes ...)`,
  ].filter(Boolean);
  return `error: ${err.message} (${err.code})\n${more.map((l) => `${l}\n`).join("")}`;
}

// --- running a command -------------------------------------------------------------------------

export async function run(argv: string[], raw: Io): Promise<number> {
  const io: Io = {
    ...raw,
    out: (s) => raw.out(redact(s)),
    err: (s) => raw.err(redact(s)),
  };
  // First pass only finds the command words and the mode; the command's own flags come next.
  const pre = parseArgs({
    args: argv,
    options: GLOBAL,
    allowPositionals: true,
    strict: false,
  });
  const json = pre.values.json === true;
  try {
    if (pre.values.version) {
      io.out(`${pkg.version}\n`);
      return 0;
    }
    const [w0, w1] = pre.positionals;
    if (w0 === undefined) {
      io.out(`${topHelp()}\n`);
      return 0;
    }
    const group = commands.filter((c) => c.words[0] === w0);
    if (!group.length)
      throw usage(`unknown command '${w0}'; run 'showbug --help'`);
    const cmd = group.find((c) => c.words.length === 1 || c.words[1] === w1);
    if (!cmd) {
      const subs = group.map((c) => c.words[1]).join(", ");
      if (w1) throw usage(`unknown subcommand '${w1}' for '${w0}' (${subs})`);
      if (!pre.values.help)
        throw usage(`missing subcommand for '${w0}' (${subs})`);
      io.out(`${groupHelp(group)}\n`);
      return 0;
    }
    if (pre.values.help) {
      io.out(`${cmdHelp(cmd)}\n`);
      return 0;
    }
    return await execute(cmd, argv, io, json);
  } catch (e) {
    const err =
      e instanceof CliError
        ? e
        : new CliError(
            "internal_error",
            e instanceof Error ? e.message : String(e),
            1,
          );
    io.err(failure(err, json));
    return err.exit;
  }
}

async function execute(cmd: Cmd, argv: string[], io: Io, json: boolean) {
  const flags = flagsOf(cmd);
  const options: Record<string, Opt> = { ...GLOBAL };
  for (const [k, x] of Object.entries(flags))
    options[k] = {
      type: x.bool ? "boolean" : "string",
      ...(x.multi && { multiple: true }),
    };
  let parsed;
  try {
    parsed = parseArgs({ args: argv, options, allowPositionals: true });
  } catch (e) {
    throw usage(
      `${(e as Error).message.split(". ")[0]} (see 'showbug ${cmd.words.join(" ")} --help')`,
    );
  }
  const v: Vals = parsed.values;
  const pos = parsed.positionals.slice(cmd.words.length);
  const hint = `usage: showbug ${cmd.usage}`;
  if (pos.length < cmd.args.length)
    throw usage(`missing <${cmd.args[pos.length]}>; ${hint}`);
  if (pos.length > cmd.args.length)
    throw usage(`unexpected argument '${pos[cmd.args.length]}'; ${hint}`);
  for (const [k, x] of Object.entries(flags))
    if (x.required && v[k] === undefined)
      throw usage(`missing --${k}; ${hint}`);
  const a: Args = Object.fromEntries(cmd.args.map((n, i) => [n, pos[i]]));
  const c = context(io, a, v, json);

  cmd.check?.(c);
  if (!("run" in cmd)) needToken(c.s.token); // fail before prompting
  const risky =
    typeof cmd.destructive === "function"
      ? cmd.destructive(c)
      : cmd.destructive;
  if (risky && v.yes !== true) {
    if (!io.tty)
      throw usage(
        "this command is destructive: pass --yes to run it without a prompt",
      );
    const what = `${cmd.about}: ${cmd.args.map((n) => a[n]).join(" ")}. Continue? [y/N] `;
    if (!/^y(es)?$/i.test((await io.ask(what)).trim()))
      throw new CliError("aborted", "not confirmed, nothing was changed", 1);
  }

  const answer = "run" in cmd ? await cmd.run(c) : await call(cmd, c);
  const data = cmd.after ? await cmd.after(answer, c) : answer;
  io.out(
    `${
      json
        ? JSON.stringify(data)
        : cmd.show
          ? cmd.show(data, c)
          : cmd.items && isRow(data)
            ? list(data, cmd.items, cmd.cols)
            : isRow(data)
              ? kv(data)
              : JSON.stringify(data, null, 2)
    }\n`,
  );
  const note = typeof cmd.note === "function" ? cmd.note(data) : cmd.note;
  if (!json && note) io.out(`${note}\n`);
  return cmd.exit?.(data) ?? 0;
}

function context(io: Io, a: Args, v: Vals, json: boolean): Ctx {
  const file = loadConfig(io.env);
  const s = settings(
    io.env,
    {
      token: str(v.token),
      apiUrl: str(v["api-url"]),
      org: str(v.org),
      allowInsecure: v["allow-insecure"] === true,
    },
    file,
  );
  const options = (token?: string) => ({
    apiUrl: s.apiUrl,
    token,
    ua: `showbug-cli/${pkg.version}`,
    sleep: io.sleep,
    onRetry: json ? undefined : (note: string) => io.err(`${note}\n`),
  });
  const clientFor = (token?: string) => createClient(options(token));
  let main: Client | undefined;
  let raw: Fetcher | undefined;
  return {
    io,
    a,
    v,
    s,
    file,
    json,
    client: (m, p, r) => (main ??= clientFor(needToken(s.token)))(m, p, r),
    fetcher: (m, p, r) =>
      (raw ??= createFetcher(options(needToken(s.token))))(m, p, r),
    clientFor,
    useToken: (token, org) => {
      s.token = token;
      s.org ??= org;
      main = raw = undefined;
    },
    // The token's only org, looked up on first need.
    org: async () => {
      if (s.org) return s.org;
      const me = (await clientFor(needToken(s.token))("GET", "/me")) as {
        orgs?: { id: string }[];
      };
      const orgs = me.orgs ?? [];
      if (orgs.length !== 1)
        throw orgs.length
          ? usage(
              `this token reaches several organisations: pass --org <id> (${orgs.map((o) => o.id).join(", ")})`,
            )
          : new CliError("config", "this token belongs to no organisation", 3);
      s.org = orgs[0].id;
      if (s.token === file.token) {
        try {
          saveConfig(io.env, { ...file, org: s.org });
        } catch {
          // only a cache: a read-only config dir must not fail the command
        }
      }
      return s.org;
    },
  };
}

const has = (d: unknown, key: string) => {
  const items = isRow(d) ? d[key] : undefined;
  return Array.isArray(items) && items.length > 0;
};

/** Builds the request from the table entry, waits for a first result, follows --all, and returns the answer. */
async function call(cmd: HttpCmd, c: Ctx) {
  const method = typeof cmd.method === "function" ? cmd.method(c) : cmd.method;
  const tpl = typeof cmd.url === "function" ? cmd.url(c) : cmd.url;
  // Everything that can be a usage error comes before the first network call (the org lookup).
  const body = await cmd.body?.(c);
  if (
    cmd.partial &&
    !Object.values((body ?? {}) as Row).some((x) => x !== undefined)
  )
    throw usage(
      `nothing to change: pass at least one flag (see 'showbug ${cmd.words.join(" ")} --help')`,
    );
  const limit = cmd.waits && c.v.wait === true ? timeout(c) * 1000 : 0;
  const vars: Args = {
    ...c.a,
    ...(tpl.includes("{org}") && { org: await c.org() }),
  };
  const path = tpl.replace(/\{(\w+)\}/g, (m: string, k: string) =>
    vars[k] === undefined ? m : encodeURIComponent(vars[k]),
  );
  const key =
    str(c.v["idempotency-key"]) ?? (cmd.create ? randomUUID() : undefined);
  const query: Query = {
    ...cmd.query?.(c),
    ...(cmd.paged && { limit: str(c.v.limit), cursor: str(c.v.cursor) }),
  };
  const get = (q: Query) => c.client(method, path, { query: q, body, key });
  let first = await get(query);
  if (limit && cmd.items) {
    // --wait: ask again, gently, until there is something (the clock is the sum of the pauses)
    let waited = 0;
    for (let attempt = 0; !has(first, cmd.items); attempt++) {
      if (waited >= limit)
        throw new CliError(
          "timeout",
          `no ${cmd.items} arrived within ${limit / 1000} seconds`,
          1,
        );
      if (attempt === 0 && !c.json) c.io.err(`waiting for ${cmd.items}...\n`);
      const ms = Math.min(pause(attempt), limit - waited);
      await c.io.sleep(ms);
      waited += ms;
      first = await get(query);
    }
  }
  return cmd.paged && c.v.all === true && cmd.items && isRow(first)
    ? drain(first, cmd.items, get, query)
    : first;
}

/** --all: follow nextCursor, then answer as one page (same key, all items, nextCursor null). */
async function drain(
  first: Row,
  items: string,
  get: (q: Query) => Promise<unknown>,
  query: Query,
) {
  const all = [...((first[items] as unknown[] | undefined) ?? [])];
  let last = query.cursor;
  let next = first.nextCursor;
  while (typeof next === "string" && next !== last) {
    const page = (await get({ ...query, cursor: next })) as Row;
    all.push(...((page[items] as unknown[] | undefined) ?? []));
    last = next;
    next = page.nextCursor;
  }
  return { ...first, [items]: all, nextCursor: null };
}
