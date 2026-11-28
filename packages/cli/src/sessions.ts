import {
  createWriteStream,
  existsSync,
  mkdirSync,
  renameSync,
  rmSync,
  statSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { CliError, read, usage } from "./client";
import { needToken } from "./config";
import type { Me } from "./login";
import { type Ctx, str } from "./types";

const UNITS: Record<string, number> = {
  s: 1e3,
  m: 60e3,
  h: 3600e3,
  d: 86400e3,
  w: 604800e3,
};

/** `--since`: how far back (30s, 10m, 2h, 1d, 1w), or a date. As an ISO time. */
export function since(value: string, now: number) {
  const m = /^(\d+)([smhdw])$/.exec(value.trim());
  if (m) return new Date(now - Number(m[1]) * UNITS[m[2]]).toISOString();
  const t = /^\d{4}-\d{2}-\d{2}/.test(value) ? Date.parse(value) : NaN;
  if (Number.isNaN(t))
    throw usage("--since takes a length of time such as 10m, 2h or 1d, or a date");
  return new Date(t).toISOString();
}

/**
 * The `from` and `to` of a sessions query. With --wait and no start given, it waits for what arrives from now on:
 * a wait that met last week's sessions would end before it began.
 */
export function window(c: Ctx) {
  const back = str(c.v.since);
  const from = str(c.v.from);
  if (back && from) throw usage("use --since or --from, not both");
  const start = back
    ? since(back, c.io.now())
    : (from ??
      (c.v.wait === true ? new Date(c.io.now()).toISOString() : undefined));
  return { from: start, to: str(c.v.to) };
}

/** `--timeout` seconds for --wait (default 2 minutes, at most an hour). */
export function timeout(c: Ctx) {
  const t = str(c.v.timeout);
  if (t === undefined) return 120;
  if (!/^\d+$/.test(t) || Number(t) < 1 || Number(t) > 3600)
    throw usage("--timeout is a number of seconds from 1 to 3600");
  return Number(t);
}

/** 2 s, then 3, 5, 8 and 10 s apart: quick while the first report is likely, gentle after. */
export const pause = (attempt: number) =>
  [2000, 3000, 5000, 8000][attempt] ?? 10_000;

export const size = (n: number) =>
  n < 1024
    ? `${n} B`
    : n < 1024 ** 2
      ? `${(n / 1024).toFixed(1)} KB`
      : `${(n / 1024 ** 2).toFixed(1)} MB`;

/** The dashboard link to a session: what the dashboard says it is at, plus the organisation and the id. */
export async function openSession(c: Ctx) {
  const org = await c.org();
  const me = (await c.client("GET", "/me")) as Me;
  if (!me.dashboardUrl)
    throw new CliError(
      "no_dashboard_url",
      "the API did not say where the dashboard is: open the session from its Sessions page",
      1,
    );
  const url = `${me.dashboardUrl.replace(/\/+$/, "")}/dashboard/${encodeURIComponent(org)}/sessions/${encodeURIComponent(c.a.session)}`;
  if (c.v.open === true) c.io.open(url);
  return { url };
}

const isDir = (path: string) => existsSync(path) && statSync(path).isDirectory();

/**
 * One file of a session: the API's answer, or the file it points at when the recording sits in the bucket. The
 * Authorization header goes only to the API's own origin: a link to the bucket carries its own signature.
 */
async function fetchFile(c: Ctx, path: string) {
  const api = new URL(c.s.apiUrl).origin;
  let res = await c.fetcher("GET", path, {
    query: { redirect: "true" },
    manual: true,
    timeoutMs: 600_000,
  });
  for (let hops = 0; res.status >= 300 && res.status < 400; hops++) {
    const to = res.headers.get("location");
    if (!to || hops === 3)
      throw new CliError("bad_redirect", "the API sent the download somewhere unusable", 1);
    const target = new URL(to, c.s.apiUrl);
    await res.body?.cancel();
    res = await fetch(target, {
      headers: {
        "user-agent": "showbug-cli",
        ...(target.origin === api && {
          authorization: `Bearer ${needToken(c.s.token)}`,
        }),
      },
      redirect: "manual",
      signal: AbortSignal.timeout(600_000),
    });
  }
  if (!res.ok) await read(res); // throws the API's own error
  return res;
}

async function save(res: Response, file: string) {
  mkdirSync(dirname(file), { recursive: true });
  const part = `${file}.part`;
  try {
    await pipeline(
      Readable.fromWeb(res.body as Parameters<typeof Readable.fromWeb>[0]),
      createWriteStream(part),
    );
    renameSync(part, file);
  } catch (e) {
    rmSync(part, { force: true });
    throw e;
  }
  return statSync(file).size;
}

/** `sessions download`: the screen recording and/or the page-replay events of a session, as files. */
export async function downloadSession(c: Ctx) {
  const wants = [
    ...(c.v.video === true ? (["media"] as const) : []),
    ...(c.v.events === true ? (["events"] as const) : []),
  ];
  if (!wants.length) throw usage("say what to download: --video, --events or both");
  const out = str(c.v.out);
  const target = out ? resolve(c.io.cwd, out) : c.io.cwd;
  const folder = !out || /[\\/]$/.test(out) || isDir(target);
  if (wants.length > 1 && !folder)
    throw usage("--out must be a folder when you download both");
  const org = await c.org();
  const files: Record<string, unknown>[] = [];
  for (const kind of wants) {
    const res = await fetchFile(c, `/orgs/${org}/sessions/${c.a.session}/${kind}`);
    const type = res.headers.get("content-type") ?? "";
    const name =
      kind === "events"
        ? `${c.a.session}-events.json`
        : `${c.a.session}.${type.includes("mp4") ? "mp4" : "webm"}`;
    const file = folder ? join(target, name) : target;
    const bytes = await save(res, file);
    files.push({ kind: kind === "media" ? "video" : "events", path: file, bytes });
  }
  return { ok: true, files };
}
