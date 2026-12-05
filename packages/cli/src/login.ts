import { hostname } from "node:os";
import { CliError, usage } from "./client";
import { TOKEN_RE, saveConfig } from "./config";
import { type Row, kv } from "./output";
import { type Ctx, str } from "./types";

/**
 * Every scope a token can hold (apps/api/app/tenancy/scopes.py; a test keeps the two in step). `--scopes full` and
 * `developer` are built from it. Read-only is not: it sends no list, and the API's own default (every `:read` scope) applies.
 */
export const SCOPES = [
  "org:read",
  "org:write",
  "projects:read",
  "projects:write",
  "keys:read",
  "keys:write",
  "members:read",
  "members:write",
  "integrations:read",
  "integrations:write",
  "sessions:read",
  "sessions:write",
  "comments:read",
  "comments:write",
  "notifications:read",
  "notifications:write",
  "audit:read",
  "usage:read",
];

/** The dashboard's presets (its token form has the same three). */
const PRESETS: Record<string, (scope: string) => boolean> = {
  developer: (s) =>
    /^(projects|keys|integrations):/.test(s) || s === "sessions:read",
  full: () => true,
};

/**
 * `--scopes`: a preset, or scope names separated by commas (the API says which it does not know).
 * Undefined is read-only, the default: nothing is sent, so the API grants every `:read` scope it has.
 */
export function parseScopes(value: string | undefined): string[] | undefined {
  const text = (value ?? "read-only").trim();
  if (text.toLowerCase() === "read-only") return undefined;
  const preset = PRESETS[text.toLowerCase()];
  if (preset) return SCOPES.filter(preset);
  const names = text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  if (!names.length)
    throw usage(
      "--scopes takes read-only, developer, full or scope names separated by commas",
    );
  return names;
}

/** A `:write` scope allows the `:read` of the same resource; show both, as the API treats them. */
export const effective = (scopes: string[]) =>
  [
    ...new Set(
      scopes.flatMap((s) =>
        s.endsWith(":write") ? [s, s.replace(/:write$/, ":read")] : [s],
      ),
    ),
  ].sort();

export type Me = {
  user?: { name?: string | null; email?: string };
  orgs?: { id: string; name: string; role?: string }[];
  token?: { id: string; name: string; scopes?: string[]; expiresAt?: string };
  apiUrl?: string;
  loaderUrl?: string;
  dashboardUrl?: string;
  docsUrl?: string;
};

export const showMe = (d: unknown) => {
  const { user, orgs, token, apiUrl, loaderUrl, dashboardUrl, docsUrl } =
    d as Me;
  const org = orgs?.[0];
  return kv({
    user:
      user &&
      [user.name, user.email && `<${user.email}>`].filter(Boolean).join(" "),
    org:
      org && `${org.name} (${org.id})${org.role ? `, role ${org.role}` : ""}`,
    token: token && `${token.name} (${token.id})`,
    scopes: token?.scopes && effective(token.scopes).join(", "),
    expires: token?.expiresAt,
    api: apiUrl,
    dashboard: dashboardUrl,
    docs: docsUrl,
    loader: loaderUrl,
  });
};

/** Only a web page is ever opened, whatever the server sent: as the address it parses to, and never with a quote. */
const pageUrl = (u: string) => {
  try {
    const url = new URL(u);
    return /^https?:$/.test(url.protocol) && !url.href.includes('"')
      ? url.href
      : undefined;
  } catch {
    return undefined;
  }
};

/** How to open a page, with the link as one argument and no shell: `cmd /c start` would run the `&calc` of a link. */
export const browserCommand = (platform: string, url: string) =>
  platform === "darwin"
    ? ["open", url]
    : platform === "win32"
      ? ["rundll32", "url.dll,FileProtocolHandler", url]
      : ["xdg-open", url];

type Code = {
  deviceCode?: string;
  userCode?: string;
  verificationUri?: string;
  verificationUriComplete?: string;
  expiresIn?: number;
  interval?: number;
  scopes?: string[];
};

type Options = {
  scopes?: string[];
  name?: string;
  days?: number;
  browser: boolean;
};

/**
 * Browser sign-in (RFC 8628): ask for a code, show it, and poll until the person approves it in the dashboard.
 * What is said goes to stderr, so stdout stays the result; with --json the code is one JSON line there.
 */
export async function deviceLogin(c: Ctx, o: Options): Promise<Me> {
  const { io } = c;
  const anon = c.clientFor();
  const code = (await anon("POST", "/device/code", {
    body: {
      clientName: (o.name ?? `showbug CLI on ${hostname()}`).slice(0, 60),
      ...(o.scopes && { scopes: o.scopes }),
      ...(o.days && { expiresInDays: o.days }),
    },
    retry: true,
  })) as Code;
  if (!code.deviceCode || !code.userCode || !code.verificationUri)
    throw new CliError(
      "bad_response",
      "the API did not answer with a device code; check the API URL and that it is up to date",
      1,
    );
  const url =
    code.verificationUriComplete ??
    `${code.verificationUri}?code=${code.userCode}`;
  const granted = code.scopes ?? o.scopes ?? [];
  const limit = (code.expiresIn ?? 600) * 1000;
  if (c.json)
    io.err(
      `${JSON.stringify({ event: "device_code", verificationUri: code.verificationUri, verificationUriComplete: url, userCode: code.userCode, expiresIn: code.expiresIn, interval: code.interval, scopes: granted })}\n`,
    );
  else
    io.err(
      `${[
        "To sign in, open this page and approve the request:",
        `  ${url}`,
        `or open ${code.verificationUri} and enter the code ${code.userCode}`,
        `Access requested: ${granted.join(", ") || "read-only"}`,
        `Waiting for approval (the code works for ${Math.max(1, Math.round(limit / 60_000))} minutes; Ctrl-C to stop)...`,
      ].join("\n")}\n`,
    );
  const link = o.browser ? pageUrl(url) : undefined;
  if (link) io.open(link);

  let interval = Math.max(1, code.interval ?? 5) * 1000;
  let waited = 0;
  for (;;) {
    await io.sleep(interval); // the first poll is a whole interval after the code is shown, as the standard asks
    waited += interval;
    try {
      const done = (await anon("POST", "/device/token", {
        body: { deviceCode: code.deviceCode },
        retry: true,
      })) as Row;
      return await finish(c, done);
    } catch (e) {
      if (!(e instanceof CliError)) throw e;
      if (e.code === "slow_down") interval += 5000;
      else if (e.code === "access_denied")
        throw new CliError(
          e.code,
          "the sign-in was denied in the browser",
          3,
          e.status,
          e.body,
        );
      else if (e.code === "expired_token")
        throw new CliError(
          e.code,
          "the code expired before it was approved: run `showbug login` again",
          3,
          e.status,
          e.body,
        );
      else if (e.code !== "authorization_pending") throw e;
    }
    if (waited >= limit)
      throw new CliError(
        "expired_token",
        "the code expired before it was approved: run `showbug login` again",
        3,
      );
  }
}

async function finish(c: Ctx, done: Row): Promise<Me> {
  const token = typeof done.token === "string" ? done.token : "";
  if (!TOKEN_RE.test(token))
    throw new CliError(
      "bad_response",
      "the API approved the sign-in but did not send an API token",
      1,
    );
  return save(c, token, str(done.orgId));
}

/** Checks a token with /me, keeps it as the saved login, and uses it from here on. */
async function save(c: Ctx, token: string, fallbackOrg?: string): Promise<Me> {
  const me = (await c.clientFor(token)("GET", "/me")) as Me;
  const org = me.orgs?.[0]?.id ?? fallbackOrg;
  saveConfig(c.io.env, { apiUrl: c.s.apiUrl, token, org });
  c.useToken(token, org);
  return me;
}

/**
 * `login`: a token given with --token, SHOWBUG_TOKEN, --stdin, --paste or piped in is checked and saved; otherwise
 * the browser sign-in runs.
 */
export async function login(c: Ctx): Promise<Me> {
  const { io, v } = c;
  if (v.paste === true && !io.tty)
    throw usage("--paste needs a terminal: pipe the token in with --stdin instead");
  const piped = v.stdin === true || (!io.tty && v.paste !== true);
  const typed =
    str(v.token) ||
    io.env.SHOWBUG_TOKEN ||
    (v.paste === true
      ? await io.ask("Showbug API token: ", true)
      : piped
        ? (await io.readStdin()).split(/\r?\n/)[0]
        : undefined);
  if ((v.stdin === true || v.paste === true) && !typed?.trim())
    throw usage(`${v.paste === true ? "--paste" : "--stdin"}: no token given`);
  if (typed?.trim()) {
    const token = typed.trim();
    if (!TOKEN_RE.test(token))
      throw usage(
        "not a Showbug API token (expected sbp_ followed by 43 characters)",
      );
    return save(c, token);
  }
  const days = str(v["expires-days"]);
  if (
    days !== undefined &&
    !(/^\d+$/.test(days) && Number(days) >= 1 && Number(days) <= 365)
  )
    throw usage("--expires-days must be a whole number from 1 to 365");
  return deviceLogin(c, {
    scopes: parseScopes(str(v.scopes)),
    name: str(v.name),
    days: days ? Number(days) : undefined,
    browser: v["no-browser"] !== true,
  });
}
