import { CliError, usage } from "./client";
import type { Row } from "./output";
import { size } from "./sessions";
import { type Ctx, str } from "./types";

type Check = {
  check: string;
  ok: boolean;
  fix: string | null;
  detail: string | null;
};

const MAX_PAGE = 1_000_000;
const MAX_SENT = 12_000;

/**
 * The page, fetched from this machine, so a page on localhost works. A person's page is theirs: only the script
 * tags that could be Showbug's go to the API (also keeps the request small). Undefined when the page did not load.
 */
async function fetchPage(
  url: string,
): Promise<
  | { ok: false; error: string }
  | { ok: true; html: string; status: number; bytes: number }
> {
  let res: Response;
  try {
    res = await fetch(url, {
      redirect: "follow",
      headers: { accept: "text/html,*/*;q=0.5", "user-agent": "showbug-cli doctor" },
      signal: AbortSignal.timeout(15_000),
    });
  } catch (e) {
    const cause = (e as { cause?: { code?: string } }).cause;
    return { ok: false, error: cause?.code ?? (e as Error).message };
  }
  const chunks: Buffer[] = [];
  let bytes = 0;
  const reader = res.body?.getReader();
  while (reader && bytes < MAX_PAGE) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(Buffer.from(value));
    bytes += value.length;
  }
  await reader?.cancel().catch(() => undefined);
  if (!res.ok) return { ok: false, error: `HTTP ${res.status}` };
  return {
    ok: true,
    html: Buffer.concat(chunks).toString("utf8"),
    status: res.status,
    bytes,
  };
}

/** The `<script>` tags that name Showbug's loader or carry a data-key, and Next.js's inline calls that load one. */
export function scriptsOf(html: string) {
  const keep: string[] = [];
  for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    const [, attrs, body] = m;
    if (/\bdata-key\s*=|\bsrc\s*=\s*["'][^"']*(?:loader|\/sdk\/)/i.test(attrs))
      keep.push(`<script${attrs}></script>`);
    else if (/__next_s/.test(body) && /loader|\/sdk\/|data-key/.test(body))
      keep.push(`<script>${body.slice(0, 2000)}</script>`);
  }
  // Never empty: an empty `html` could read as "not given", and the API would then fetch the page itself.
  return keep.join("\n").slice(0, MAX_SENT) || "<!-- no Showbug script in this page -->";
}

const tidy = (k: Row): Check => ({
  check: String(k.check),
  ok: k.ok === true,
  fix: typeof k.fix === "string" ? k.fix : null,
  detail: typeof k.detail === "string" ? k.detail : null,
});

/** The project's own readiness: a key that works, origins that are allowed, and an install endpoint that answers. */
async function project(c: Ctx, path: string, name: string): Promise<Check[]> {
  const checks: Check[] = [];
  try {
    const d = (await c.client("GET", `${path}/install`)) as Row;
    checks.push({
      check: "install",
      ok: true,
      fix: null,
      detail: `loads from ${d.loaderUrl}`,
    });
    checks.push({
      check: "key",
      ok: true,
      fix: null,
      detail: [d.keyId, d.publicKey].filter(Boolean).join(" "),
    });
  } catch (e) {
    if (!(e instanceof CliError && e.code === "no_active_key")) throw e;
    checks.push({
      check: "key",
      ok: false,
      fix: `showbug keys create ${name}`,
      detail: "the project has no active key",
    });
  }
  const { origins = [] } = (await c.client("GET", `${path}/origins`)) as {
    origins?: string[];
  };
  checks.push({
    check: "origins",
    ok: origins.length > 0,
    fix: origins.length
      ? null
      : `showbug origins add ${name} https://your-site.example`,
    detail: origins.join(", ") || "no origin is allowed to report",
  });
  return checks;
}

/** `doctor`: is Showbug installed on this page, and allowed there? Without --url, is the project ready? */
export async function doctor(c: Ctx): Promise<Row> {
  const path = `/orgs/${await c.org()}/projects/${c.a.project}`;
  const url = str(c.v.url);
  const checks: Check[] = [];
  let origin: string | undefined;
  let covered = false;
  if (url) {
    let page: URL;
    try {
      page = new URL(url);
      if (!/^https?:$/.test(page.protocol)) throw new Error("scheme");
    } catch {
      throw usage(`--url must be a web address such as http://localhost:3000/, not '${url}'`);
    }
    origin = page.origin;
    const got = await fetchPage(url);
    if (!got.ok)
      checks.push({
        check: "page",
        ok: false,
        fix: `Is the app running at ${page.origin}? Start it, or pass the address of a page that loads.`,
        detail: got.error,
      });
    else {
      checks.push({
        check: "page",
        ok: true,
        fix: null,
        detail: `HTTP ${got.status}, ${size(got.bytes)}`,
      });
      const answer = (await c.client("POST", `${path}/verify`, {
        body: { url, html: scriptsOf(got.html) },
        retry: true, // a check changes nothing, so asking again is safe
      })) as Row;
      // The page was fetched here, so this side's word on it stands.
      for (const k of Array.isArray(answer.checks) ? (answer.checks as Row[]) : [])
        if (k.check !== "page") checks.push(tidy(k));
      if (typeof answer.origin === "string") origin = answer.origin;
      covered = true;
    }
  }
  if (!covered) checks.push(...(await project(c, path, c.a.project)));
  return {
    ok: checks.every((k) => k.ok),
    ...(url && { url, origin }),
    checks,
  };
}

export function showDoctor(d: unknown) {
  const { ok, checks } = d as { ok: boolean; checks: Check[] };
  const width = Math.max(...checks.map((k) => k.check.length));
  return [
    ...checks.flatMap((k) => [
      `${k.ok ? "ok  " : "FAIL"}  ${k.check.padEnd(width)}  ${k.detail ?? ""}`.trimEnd(),
      ...(!k.ok && k.fix ? [`      fix: ${k.fix}`] : []),
    ]),
    "",
    ok
      ? "All checks passed."
      : `${checks.filter((k) => !k.ok).length} check(s) failed.`,
  ].join("\n");
}
