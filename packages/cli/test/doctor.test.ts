import { afterEach, describe, expect, test } from "bun:test";
import { scriptsOf } from "../src/doctor";
import { kit } from "./kit";

const { fake, sb, line } = kit();

// --- a site to check ---------------------------------------------------------------------------------

const servers: { stop: (force: boolean) => void }[] = [];
afterEach(() => {
  for (const s of servers.splice(0)) s.stop(true);
});
/** A page server: path -> html, or a ready Response. Gives its origin. */
function site(routes: Record<string, string | Response>) {
  const server = Bun.serve({
    port: 0,
    fetch(req) {
      const found = routes[new URL(req.url).pathname];
      if (found === undefined) return new Response("no such page", { status: 404 });
      return typeof found === "string"
        ? new Response(found, { headers: { "content-type": "text/html" } })
        : found;
    },
  });
  servers.push(server);
  return `http://127.0.0.1:${server.port}`;
}

const TAG = (key: string) =>
  `<script src="https://app.example.test/sdk/loader.js" data-key="${key}" data-api="https://api.example.test" async></script>`;
const page = (body: string) => `<!doctype html><html><body><h1>Hi</h1>${body}</body></html>`;
const allow = (origin: string) =>
  (fake.projects.get("prj_1")!.allowedOrigins as string[]).push(origin);
const verify = () => fake.seen.find((s) => s.path.endsWith("/verify"));

describe("doctor on a page", () => {
  test("a page with the tag, the key and an allowed origin passes every check", async () => {
    const origin = site({ "/": page(TAG("pk_demo_key_1")) });
    allow(origin);
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`]);
    expect(r.code).toBe(0);
    for (const word of ["ok    page", "ok    tag", "ok    key", "ok    origin", "All checks passed."])
      expect(r.out).toContain(word);
    expect(r.out).not.toContain("FAIL");
    // the page was fetched here: only a small, relevant part of it is sent, with its address
    expect(verify()!.body).toEqual({ url: `${origin}/`, html: TAG("pk_demo_key_1").replace("></script>", "></script>") .replace(/ async>/, " async>") });
  });

  test("a page without the tag fails, says how to fix it, and exits 1", async () => {
    const origin = site({ "/": page("<p>nothing here</p>") });
    allow(origin);
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`]);
    expect(r.code).toBe(1);
    expect(r.out).toMatch(/FAIL\s+tag/);
    expect(r.out).toContain("fix: Add the snippet before </body>.");
    expect(r.out).toContain("check(s) failed.");
    // nothing about the page, only that no script was found, goes to the API
    expect(verify()!.body).toEqual({
      url: `${origin}/`,
      html: "<!-- no Showbug script in this page -->",
    });
  });

  test("an origin that is not allowed is a failure that names the command that fixes it", async () => {
    const origin = site({ "/": page(TAG("pk_demo_key_1")) });
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`]);
    expect(r.code).toBe(1);
    expect(r.out).toContain(`fix: showbug origins add prj_1 ${origin}`);
  });

  test("--json is the list of checks, and the exit code still says whether they passed", async () => {
    const origin = site({ "/": page(TAG("pk_demo_key_1")) });
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`, "--json"]);
    expect(r.code).toBe(1);
    const out = JSON.parse(r.out);
    expect(out).toMatchObject({ ok: false, url: `${origin}/`, origin });
    expect(out.checks.map((k: { check: string }) => k.check)).toEqual(["page", "tag", "key", "origin"]);
    expect(out.checks.find((k: { check: string }) => k.check === "origin")).toMatchObject({
      ok: false,
      fix: `showbug origins add prj_1 ${origin}`,
    });
    expect(r.out.trim().split("\n")).toHaveLength(1);
  });

  test("this side's word on the page stands: the API's own page check is not listed twice", async () => {
    const origin = site({ "/": page(TAG("pk_demo_key_1")) });
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`, "--json"]);
    const checks = JSON.parse(r.out).checks as { check: string; detail: string | null }[];
    expect(checks.filter((k) => k.check === "page")).toHaveLength(1);
    expect(checks[0].detail).toMatch(/^HTTP 200, /);
  });

  test("a page that does not load fails the page check and still checks the project", async () => {
    const origin = site({});
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/missing`]);
    expect(r.code).toBe(1);
    expect(r.out).toMatch(/FAIL\s+page\s+HTTP 404/);
    expect(r.out).toContain(`Is the app running at ${origin}?`);
    expect(verify()).toBeUndefined();
    expect(r.out).toMatch(/ok\s+install/);
    expect(r.out).toMatch(/ok\s+key/);
  });

  test("an app that is not running fails the page check with the reason", async () => {
    const gone = Bun.serve({ port: 0, fetch: () => new Response("") });
    const origin = `http://127.0.0.1:${gone.port}`;
    gone.stop(true);
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/`]);
    expect(r.code).toBe(1);
    expect(r.out).toMatch(/FAIL\s+page\s+\S+/);
    expect(verify()).toBeUndefined();
  });

  test("a page that redirects is followed, and a very large one is read only as far as the cap", async () => {
    const big = `${TAG("pk_demo_key_1")}${"x".repeat(3_000_000)}`;
    const origin = site({
      "/old": new Response(null, { status: 302, headers: { location: "/new" } }),
      "/new": page(big),
    });
    allow(origin);
    const r = await sb(["doctor", "prj_1", "--url", `${origin}/old`]);
    expect(r.code).toBe(0);
    expect(r.out).toMatch(/ok\s+page\s+HTTP 200, 1\.\d MB/);
  });

  test("--url must be a web address, and is checked before anything is sent", async () => {
    for (const url of ["localhost:3000", "ftp://x.test", "not a url"]) {
      const r = await sb(["doctor", "prj_1", "--url", url]);
      expect([url, r.code]).toEqual([url, 2]);
    }
    expect(fake.seen).toEqual([]);
  });
});

describe("doctor on a project", () => {
  test("a ready project passes: the install answers, there is a key, and an origin is allowed", async () => {
    const r = await sb(["doctor", "prj_1"]);
    expect(r.code).toBe(0);
    expect(fake.seen.map(line)).toEqual([
      "GET /orgs/org_1/projects/prj_1/install",
      "GET /orgs/org_1/projects/prj_1/origins",
    ]);
    expect(r.out).toMatch(/ok\s+install\s+loads from https:\/\/app\.example\.test\/sdk\/loader\.js/);
    expect(r.out).toMatch(/ok\s+key\s+key_1 pk_demo_key_1/);
    expect(r.out).toMatch(/ok\s+origins\s+https:\/\/demo\.test/);
  });

  test("no active key and no origin are two failures with their fixes", async () => {
    const project = fake.projects.get("prj_1")!;
    (project.keys as { status: string }[])[0].status = "revoked";
    project.allowedOrigins = [];
    const r = await sb(["doctor", "prj_1"]);
    expect(r.code).toBe(1);
    expect(r.out).toContain("fix: showbug keys create prj_1");
    expect(r.out).toContain("fix: showbug origins add prj_1 https://your-site.example");
    expect(r.out).toContain("2 check(s) failed.");
  });

  test("a project that does not exist is the API's error, not a failed check", async () => {
    const r = await sb(["doctor", "prj_nope"]);
    expect(r.code).toBe(1);
    expect(r.err).toContain("(not_found)");
  });
});

describe("what goes to the API", () => {
  test("only the scripts that could be Showbug's, never the page or its inline scripts", () => {
    const html = page(`
      <script src="/_next/static/chunks/main.js" async></script>
      <script>window.__SECRET__ = "s3cr3t-inline"</script>
      ${TAG("pk_demo_key_1")}
      <script src="https://other.test/sdk/loader.js"></script>
      <script>self.__next_f.push([1,"a big payload"])</script>
      <script>(self.__next_s=self.__next_s||[]).push(["https://app.example.test/sdk/loader.js",{"data-key":"pk_demo_key_1"}])</script>
      <p>private page text</p>`);
    const sent = scriptsOf(html);
    expect(sent).toContain('data-key="pk_demo_key_1"');
    expect(sent).toContain("https://other.test/sdk/loader.js");
    expect(sent).toContain("__next_s");
    for (const left of ["s3cr3t-inline", "main.js", "a big payload", "private page text", "<h1>"])
      expect(sent).not.toContain(left);
  });

  test("it is never empty, and never larger than a request the API takes", () => {
    expect(scriptsOf("<html></html>")).toBe("<!-- no Showbug script in this page -->");
    const many = Array.from({ length: 500 }, (_, i) => TAG(`pk_key_number_${i}`)).join("\n");
    expect(scriptsOf(many).length).toBeLessThanOrEqual(12_000);
  });
});
