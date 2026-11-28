import {
  chmodSync,
  existsSync,
  mkdirSync,
  readFileSync,
  writeFileSync,
} from "node:fs";
import { dirname, resolve } from "node:path";
import { CliError, usage } from "./client";
import type { Row } from "./output";
import { type Ctx, type Flag, f, str } from "./types";

export const DEFAULT_ENV_NAME = "SHOWBUG_WEBHOOK_SECRET";
const NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** For a command whose answer holds a secret shown only once: put it in a file instead of on the screen. */
export const HANDOFF: Record<string, Flag> = {
  "secret-out": f(
    "Write the secret to this file (mode 0600) instead of printing it",
    "file",
  ),
  "env-file": f(
    "Write the secret to this env file as NAME=value (mode 0600) instead of printing it",
    "file",
  ),
  "env-name": f(`Variable name for --env-file (default ${DEFAULT_ENV_NAME})`, "name"),
};

const rotate =
  "rotate it with `showbug integrations rotate-secret` and keep the new one";

/** The usage mistakes, caught before anything is created: a secret must not be made and then have nowhere to go. */
export function checkHandOff({ v, io }: Ctx) {
  const out = str(v["secret-out"]);
  const name = str(v["env-name"]);
  if (name !== undefined && !str(v["env-file"]))
    throw usage("--env-name goes with --env-file");
  if (name !== undefined && !NAME.test(name))
    throw usage(`--env-name must be a variable name, such as ${DEFAULT_ENV_NAME}`);
  if (out && existsSync(resolve(io.cwd, out)) && v.yes !== true)
    throw usage(`${out} already exists: pass --yes to overwrite it`);
}

const quoted = (value: string) =>
  /^[A-Za-z0-9_.:/+=@%-]*$/.test(value) ? value : JSON.stringify(value);

/** `text` with NAME set to value: that line replaced, or one added; every other line is kept as it is. */
export function withEnvVar(text: string, name: string, value: string) {
  const eol = text.includes("\r\n") ? "\r\n" : "\n";
  const line = `${name}=${quoted(value)}`;
  const same = new RegExp(`^(?:export[ \\t]+)?${name}[ \\t]*=.*$`, "m");
  if (same.test(text)) return text.replace(same, () => line);
  return `${text === "" || text.endsWith("\n") ? text : text + eol}${line}${eol}`;
}

/** What NAME is set to in an env file, unquoted; undefined when it is not set. */
export function envVar(text: string, name: string) {
  const m = new RegExp(`^(?:export[ \\t]+)?${name}[ \\t]*=(.*)$`, "m").exec(text);
  if (!m) return undefined;
  const raw = m[1].trim();
  return /^(["']).*\1$/.test(raw) ? raw.slice(1, -1) : raw;
}

function privately(path: string, text: string, overwrite: boolean) {
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  writeFileSync(path, text, { mode: 0o600, flag: overwrite ? "w" : "wx" });
  chmodSync(path, 0o600); // a file that was there keeps its old mode otherwise
}

/**
 * After the API answered: if the caller asked for the secret to go to a file, write it there (mode 0600) and take it
 * out of what is printed. Without the flags the answer is untouched, and the command's note says to keep it.
 */
export function handOff(data: unknown, c: Ctx): unknown {
  const out = str(c.v["secret-out"]);
  const envFile = str(c.v["env-file"]);
  if (!out && !envFile) return data;
  const { secret, ...rest } = data as Row;
  if (typeof secret !== "string" || !secret)
    throw new CliError(
      "no_secret",
      `the API sent no secret (a replayed create leaves it out): ${rotate}`,
      1,
    );
  const where: Row = {};
  try {
    if (out) {
      const path = resolve(c.io.cwd, out);
      privately(path, `${secret}\n`, c.v.yes === true);
      where.secretFile = path;
    }
    if (envFile) {
      const path = resolve(c.io.cwd, envFile);
      const name = str(c.v["env-name"]) ?? DEFAULT_ENV_NAME;
      const before = existsSync(path) ? readFileSync(path, "utf8") : "";
      privately(path, withEnvVar(before, name, secret), true);
      where.secretEnv = `${name} in ${path}`;
    }
  } catch (e) {
    throw new CliError(
      "secret_not_saved",
      `the secret could not be saved (${(e as Error).message}) and is not shown again: ${rotate}`,
      1,
    );
  }
  return { ...rest, ...where };
}
