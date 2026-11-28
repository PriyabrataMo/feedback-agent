import type { Client, Fetcher } from "./client";
import type { Config, Settings } from "./config";

export type Io = {
  env: Record<string, string | undefined>;
  out: (s: string) => void;
  err: (s: string) => void;
  /** stdin and stderr are terminals, so prompting is possible */
  tty: boolean;
  readStdin: () => Promise<string>;
  ask: (prompt: string, hidden?: boolean) => Promise<string>;
  sleep: (ms: number) => Promise<void>;
  /** Where relative paths start. */
  cwd: string;
  /** Milliseconds since the epoch. */
  now: () => number;
  /** Best effort: show a page in the user's browser. Never throws. */
  open: (url: string) => void;
};
export type Vals = Record<
  string,
  string | boolean | (string | boolean)[] | undefined
>;
export type Args = Record<string, string>;
export type Flag = {
  help: string;
  arg?: string;
  bool?: boolean;
  multi?: boolean;
  required?: boolean;
};
export type Ctx = {
  io: Io;
  a: Args;
  v: Vals;
  s: Settings;
  file: Config;
  json: boolean;
  /** The saved login's client; fails with an auth error when there is no token. */
  client: Client;
  /** The same, handing back the response unread (a download). */
  fetcher: Fetcher;
  /** A client for another token, or for none (the device-code endpoints). */
  clientFor: (token?: string) => Client;
  org: () => Promise<string>;
  /** After a login inside a command: use this token (and its organisation) from now on. */
  useToken: (token: string, org?: string) => void;
};

export const str = (x: unknown) => (typeof x === "string" ? x : undefined);
export const strs = (x: unknown) =>
  Array.isArray(x)
    ? x.filter((y): y is string => typeof y === "string")
    : undefined;
export const csv = (x: unknown) =>
  str(x)
    ?.split(",")
    .map((s) => s.trim())
    .filter(Boolean);

export const f = (
  help: string,
  arg = "value",
  more: Partial<Flag> = {},
): Flag => ({
  help,
  arg,
  ...more,
});
