import { existsSync, readFileSync } from "node:fs";
import { CliError, usage } from "./client";
import { configFile } from "./config";
import { type Me, effective } from "./login";
import type { Row } from "./output";
import { type Ctx, str } from "./types";

type Check = { check: string; ok: boolean; detail: string | null; fix: string | null };
type Project = { id: string; name: string; slug?: string; status?: string; allowedOrigins?: string[] };
type Key = { id: string; publicKey: string; status: string };

const MAX_PAGE = 1_000_000;
const DAY = 86_400_000;
const pass = (check: string, detail: string | null = null): Check => ({ check, ok: true, detail, fix: null });
const fail = (check: string, detail: string, fix: string): Check => ({ check, ok: false, detail, fix });
const why = (e: unknown) => (e instanceof Error ? e.message : String(e));
type Cause = { code?: string; message?: string; errors?: Cause[] };
/** Node says only "fetch failed": the reason is on the cause (several, when every address was tried). */
const netWhy = (e: unknown) => {
  const c = (e as { cause?: Cause }).cause;
  return c?.code ?? c?.errors?.[0]?.code ?? c?.message ?? why(e);
};

/** The API's liveness probe; no credential is sent. */
async function reachable(apiUrl: string): Promise<string | undefined> {
  try {
    const res = await fetch(`${apiUrl}/healthz`, { signal: AbortSignal.timeout(10_000) });
    return res.ok ? undefined : `HTTP ${res.status} from ${apiUrl}/healthz`;
  } catch (e) {
    return netWhy(e);
  }
}

/** The page as this machine sees it (so localhost works), at most 1 MB. */
async function fetchPage(url: string): Promise<{ html: string } | { error: string }> {
  try {
    const res = await fetch(url, {
      headers: { accept: "text/html,*/*;q=0.5", "user-agent": "showbug-cli doctor" },
      signal: AbortSignal.timeout(15_000),
    });
    if (!res.ok) return { error: `HTTP ${res.status}` };
    return { html: (await res.text()).slice(0, MAX_PAGE) };
  } catch (e) {
    return { error: netWhy(e) };
  }
}

/** The public keys the page's Showbug script carries: a data-key attribute, or Next.js's inline Script data. */
export function keysInPage(html: string) {
  const found = new Set<string>();
  for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    const [, attrs, body] = m;
    const loader = /\/sdk\/loader\.js|data-key/i.test(attrs + body);
    if (!loader) continue;
    for (const k of `${attrs} ${body}`.matchAll(/data-key\\?["']?\s*[:=]\s*\\?["'](pk_[A-Za-z0-9_-]{6,64})/g))
      found.add(k[1]);
  }
  return [...found];
}

const named = (projects: Project[], word: string) =>
  projects.find((p) => p.id === word) ??
  projects.find((p) => p.name.toLowerCase() === word.toLowerCase() || p.slug === word);

/** `doctor`: every link from this terminal to a working widget, each with the command that fixes it. */
export async function doctor(c: Ctx): Promise<Row> {
  const checks: Check[] = [];
  const done = () => ({ ok: checks.every((k) => k.ok), checks });
  const url = str(c.v.url);
  let page: URL | undefined;
  if (url) {
    try {
      page = new URL(url);
      if (!/^https?:$/.test(page.protocol)) throw new Error("scheme");
    } catch {
      throw usage(`--url must be a web address such as http://localhost:3000/, not '${url}'`);
    }
  }

  // config
  const file = configFile(c.io.env);
  let broken = false;
  if (existsSync(file)) {
    try {
      JSON.parse(readFileSync(file, "utf8"));
    } catch {
      broken = true;
    }
  }
  checks.push(
    broken
      ? fail("config", `${file} is not valid JSON`, "showbug login (it rewrites the file)")
      : pass("config", `${existsSync(file) ? file : "no config file"}; API ${c.s.apiUrl}`),
  );

  // api
  const down = await reachable(c.s.apiUrl);
  if (down) {
    checks.push(
      fail(
        "api",
        `cannot reach ${c.s.apiUrl}: ${down}`,
        "check your network, or the API URL (--api-url, SHOWBUG_API_URL or the saved login)",
      ),
    );
    return done();
  }
  checks.push(pass("api", `${c.s.apiUrl} is up`));

  // token
  if (!c.s.token) {
    checks.push(fail("token", "not logged in", "showbug login"));
    return done();
  }
  let me: Me;
  try {
    me = (await c.client("GET", "/me")) as Me;
  } catch (e) {
    if (e instanceof CliError && e.exit === 3) {
      checks.push(fail("token", `the API refused the token: ${e.message}`, "showbug login"));
      return done();
    }
    throw e;
  }
  const t = me.token;
  const left = t?.expiresAt ? Date.parse(t.expiresAt) - Date.now() : undefined;
  const soon = left !== undefined && left < 7 * DAY;
  checks.push(
    pass(
      "token",
      [
        t ? `${t.name} (${t.id})` : "a dashboard sign-in",
        t?.expiresAt && `expires ${t.expiresAt}${soon ? `, in ${Math.max(0, Math.floor((left ?? 0) / DAY))} days: renew it with showbug login` : ""}`,
      ]
        .filter(Boolean)
        .join(", "),
    ),
  );

  // org
  let org: string;
  try {
    org = await c.org();
  } catch (e) {
    checks.push(fail("org", why(e), "pass --org <id> (or set SHOWBUG_ORG)"));
    return done();
  }
  checks.push(pass("org", org));

  const want = str(c.v.project);
  if (!want && !page) return done();

  // scopes: reading a project needs projects:read and keys:read
  if (t?.scopes) {
    const has = effective(t.scopes);
    const missing = ["projects:read", "keys:read"].filter((s) => !has.includes(s));
    if (missing.length) {
      checks.push(
        fail("scopes", `the token lacks ${missing.join(", ")}`, "showbug login --scopes developer"),
      );
      return done();
    }
  }

  // project
  const { projects = [] } = (await c.client("GET", `/orgs/${org}/projects`)) as { projects?: Project[] };
  const project = want ? named(projects, want) : projects.length === 1 ? projects[0] : undefined;
  if (!project) {
    checks.push(
      want
        ? fail("project", `no project '${want}' in ${org}`, "showbug projects list, or create one with showbug init")
        : fail("project", `${projects.length} projects in ${org}`, "pass --project <id>"),
    );
    return done();
  }
  checks.push(
    project.status === "suspended"
      ? fail("project", `${project.name} (${project.id}) is suspended`, `showbug projects update ${project.id} --status active`)
      : pass("project", `${project.name} (${project.id})`),
  );

  // key
  const { keys = [] } = (await c.client("GET", `/orgs/${org}/projects/${project.id}/keys`)) as { keys?: Key[] };
  const live = keys.filter((k) => k.status === "active");
  checks.push(
    live.length
      ? pass("key", live.map((k) => k.publicKey).join(", "))
      : fail("key", "the project has no active key", `showbug keys create ${project.id}`),
  );

  // origins
  const origins = project.allowedOrigins ?? [];
  checks.push(
    origins.length
      ? pass("origins", origins.join(", "))
      : fail(
          "origins",
          "no origin may report to this project",
          `showbug origins add ${project.id} ${page?.origin ?? "https://your-site.example"}`,
        ),
  );

  // page
  if (page && url) {
    const got = await fetchPage(url);
    if ("error" in got) {
      checks.push(fail("page", `${url}: ${got.error}`, `start the app at ${page.origin}, or pass a page that loads`));
      return done();
    }
    checks.push(pass("page", url));
    const inPage = keysInPage(got.html);
    const known = inPage.filter((k) => live.some((l) => l.publicKey === k));
    checks.push(
      !inPage.length
        ? fail("script", "no Showbug script with a data-key in the page", `showbug init (or showbug snippet ${project.id})`)
        : known.length
          ? pass("script", `uses ${known.join(", ")}`)
          : fail(
              "script",
              `the page's key ${inPage.join(", ")} is not an active key of ${project.id}`,
              `showbug snippet ${project.id} (it prints the tag with a live key)`,
            ),
    );
    if (origins.length)
      checks.push(
        origins.includes(page.origin)
          ? pass("origin", `${page.origin} is allowed`)
          : fail("origin", `${page.origin} is not allowed`, `showbug origins add ${project.id} ${page.origin}`),
      );
  }
  return done();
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
    ok ? "All checks passed." : `${checks.filter((k) => !k.ok).length} check(s) failed.`,
  ].join("\n");
}
