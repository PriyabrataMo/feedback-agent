import {
  chmodSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { CliError, usage } from "./client";

export const DEFAULT_API_URL = "https://api.showbugai.com";
export const TOKEN_RE = /^sbp_[A-Za-z0-9_-]{43}$/;

export type Config = { apiUrl?: string; token?: string; org?: string };
type Env = Record<string, string | undefined>;

export const configFile = (env: Env) =>
  join(
    env.XDG_CONFIG_HOME || join(env.HOME || homedir(), ".config"),
    "showbug",
    "config.json",
  );

/** A missing or unreadable file reads as "not logged in"; `login` rewrites it. */
export function loadConfig(env: Env): Config {
  try {
    const raw: unknown = JSON.parse(readFileSync(configFile(env), "utf8"));
    const o = (typeof raw === "object" && raw ? raw : {}) as Record<
      string,
      unknown
    >;
    const s = (k: string) =>
      typeof o[k] === "string" && o[k] ? (o[k] as string) : undefined;
    return { apiUrl: s("apiUrl"), token: s("token"), org: s("org") };
  } catch {
    return {};
  }
}

export function saveConfig(env: Env, cfg: Config) {
  const file = configFile(env);
  const dir = dirname(file);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  chmodSync(dir, 0o700);
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(cfg, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file); // atomic, and keeps the tmp file's 0600
}

/** This machine: localhost, 127.0.0.0/8, ::1 and *.localhost. Plain http is fine there and nowhere else. */
export const isLocalHost = (hostname: string) => {
  const h = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  return (
    h === "localhost" ||
    h.endsWith(".localhost") ||
    h === "::1" ||
    /^127(\.\d{1,3}){3}$/.test(h)
  );
};

/** flags > env > config file > default. A saved org belongs to the saved token, so it is only used with it. */
export function settings(
  env: Env,
  flags: {
    token?: string;
    apiUrl?: string;
    org?: string;
    allowInsecure?: boolean;
  },
  file: Config,
) {
  const token = flags.token || env.SHOWBUG_TOKEN || file.token;
  const url =
    flags.apiUrl || env.SHOWBUG_API_URL || file.apiUrl || DEFAULT_API_URL;
  let parsed: URL | undefined;
  try {
    parsed = new URL(url);
  } catch {
    // not a URL at all
  }
  if (!parsed || !/^https?:$/.test(parsed.protocol))
    throw usage(`invalid API URL '${url}' (expected http:// or https://)`);
  const insecureOk =
    flags.allowInsecure === true ||
    ["1", "true"].includes((env.SHOWBUG_ALLOW_INSECURE ?? "").toLowerCase());
  if (parsed.protocol === "http:" && !isLocalHost(parsed.hostname) && !insecureOk)
    throw usage(
      `refusing to send your token over plain http to ${parsed.host}: use https, or pass --allow-insecure (SHOWBUG_ALLOW_INSECURE=1) on a network you trust`,
    );
  const org =
    flags.org ||
    env.SHOWBUG_ORG ||
    (token && token === file.token ? file.org : undefined);
  return { token, apiUrl: url.replace(/\/+$/, ""), org };
}
export type Settings = ReturnType<typeof settings>;

export function needToken(token?: string) {
  if (!token)
    throw new CliError(
      "config",
      "no API token: run `showbug login`, set SHOWBUG_TOKEN or pass --token",
      3,
    );
  if (!TOKEN_RE.test(token))
    throw usage(
      "the API token must look like sbp_ followed by 43 letters, digits, - or _",
    );
  return token;
}
