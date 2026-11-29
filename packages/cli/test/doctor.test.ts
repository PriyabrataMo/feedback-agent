import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { keysInPage } from "../src/doctor";
import { ME } from "./fake-api";
import { kit } from "./kit";

const { fake, sb, home } = kit();
const READS = { ...ME, token: { ...ME.token, scopes: ["projects:read", "keys:read"] } };
beforeEach(() => {
  fake.me = READS; // what a project check needs
});

// A page the doctor fetches, as the person's app would serve it.
let html = "";
const site = Bun.serve({ port: 0, fetch: () => new Response(html, { headers: { "content-type": "text/html" } }) });
afterAll(() => site.stop(true));
const PAGE = `http://127.0.0.1:${site.port}/`;
const ORIGIN = `http://127.0.0.1:${site.port}`;
const tagged = (key: string) =>
  `<html><body><h1>Shop</h1><script src="${ME.loaderUrl}" data-key="${key}" data-api="${ME.apiUrl}" async></script></body></html>`;

type Check = { check: string; ok: boolean; detail: string | null; fix: string | null };
const report = async (args: string[], o = {}) => {
  const r = await sb(["doctor", "--json", ...args], o);
  const d = JSON.parse(r.out) as { ok: boolean; checks: Check[] };
  return { ...r, d, failed: d.checks.filter((k) => !k.ok).map((k) => k.check) };
};

describe("doctor", () => {
  test("with a working setup every check passes, and it exits 0", async () => {
    const r = await sb(["doctor"]);
    expect(r.code).toBe(0);
    for (const line of [/ok\s+config/, /ok\s+api\s+.+ is up/, /ok\s+token\s+ci-bot \(tok_1\)/, /ok\s+org\s+org_1/])
      expect(r.out).toMatch(line);
    expect(r.out).toContain("All checks passed.");
  });

  test("--project checks its keys and allowed origins", async () => {
    const r = await report(["--project", "Demo"]);
    expect(r.code).toBe(0);
    expect(r.d.checks.map((k) => k.check)).toEqual(["config", "api", "token", "org", "project", "key", "origins"]);
    expect(r.d.checks.find((k) => k.check === "key")?.detail).toBe("pk_demo_key_1");
  });

  test("no key and no origins: each is a failure with the command that fixes it, and it exits 1", async () => {
    const p = fake.projects.get("prj_1")!;
    (p.keys as { status: string }[])[0].status = "revoked";
    p.allowedOrigins = [];
    p.status = "suspended";
    const r = await sb(["doctor", "--project", "prj_1"]);
    expect(r.code).toBe(1);
    expect(r.out).toContain("fix: showbug keys create prj_1");
    expect(r.out).toContain("fix: showbug origins add prj_1 https://your-site.example");
    expect(r.out).toContain("fix: showbug projects update prj_1 --status active");
    expect(r.out).toContain("3 check(s) failed.");
  });

  test("not logged in: says to log in and stops there", async () => {
    const r = await report([], { env: { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" } });
    expect(r.code).toBe(1);
    expect(r.failed).toEqual(["token"]);
    expect(r.d.checks.at(-1)?.fix).toBe("showbug login");
  });

  test("a token the API refuses: log in again", async () => {
    const r = await report([], { env: { SHOWBUG_TOKEN: `sbp_${"z".repeat(43)}` } });
    expect(r.failed).toEqual(["token"]);
    expect(r.d.checks.at(-1)?.fix).toBe("showbug login");
  });

  test("an API that is down or not there: says which address, and nothing after it runs", async () => {
    fake.down = true;
    const down = await report([]);
    expect(down.failed).toEqual(["api"]);
    expect(down.d.checks.at(-1)?.detail).toContain(fake.url);
    const gone = await report([], { env: { SHOWBUG_API_URL: "http://127.0.0.1:9" } });
    expect(gone.failed).toEqual(["api"]);
    expect(gone.d.checks.at(-1)?.fix).toContain("--api-url");
  });

  test("a config file that is not JSON is named", async () => {
    mkdirSync(join(home(), "showbug"), { recursive: true });
    writeFileSync(join(home(), "showbug", "config.json"), "{ not json");
    const r = await report([]);
    expect(r.failed).toEqual(["config"]);
  });

  test("a token without the read scopes a project check needs", async () => {
    fake.me = { ...ME, token: { ...ME.token, scopes: ["org:read"] } };
    const r = await report(["--project", "prj_1"]);
    expect(r.failed).toEqual(["scopes"]);
    expect(r.d.checks.at(-1)?.fix).toBe("showbug login --scopes developer");
  });

  test("an unknown project is a failed check, not a crash", async () => {
    const r = await report(["--project", "nope"]);
    expect(r.code).toBe(1);
    expect(r.failed).toEqual(["project"]);
  });

  test("--url: the page carries a live key and its origin is allowed", async () => {
    fake.projects.get("prj_1")!.allowedOrigins = [ORIGIN];
    html = tagged("pk_demo_key_1");
    const r = await report(["--url", PAGE]);
    expect(r.code).toBe(0);
    expect(r.d.checks.map((k) => k.check)).toEqual([
      "config", "api", "token", "org", "project", "key", "origins", "page", "script", "origin",
    ]);
  });

  test("--url: a page without the script, with an old key, or on an origin that is not allowed", async () => {
    html = "<html><body>no widget</body></html>";
    const none = await report(["--url", PAGE]);
    expect(none.failed).toEqual(["script", "origin"]);
    expect(none.d.checks.find((k) => k.check === "origin")?.fix).toBe(`showbug origins add prj_1 ${ORIGIN}`);
    html = tagged("pk_someone_elses");
    const old = await report(["--url", PAGE, "--project", "prj_1"]);
    expect(old.failed).toContain("script");
    expect(old.d.checks.find((k) => k.check === "script")?.fix).toBe("showbug snippet prj_1 (it prints the tag with a live key)");
  });

  test("--url: a page that does not load says to start the app", async () => {
    const r = await report(["--url", "http://127.0.0.1:9/"]);
    expect(r.failed).toEqual(["page"]);
    expect(r.d.checks.at(-1)?.fix).toContain("start the app at http://127.0.0.1:9");
  });

  test("--url must be a web address", async () => {
    const r = await sb(["doctor", "--url", "file:///etc/passwd"]);
    expect(r.code).toBe(2);
  });
});

describe("finding the key in a page", () => {
  test("a plain tag, and what Next.js renders for its Script component", () => {
    expect(keysInPage(tagged("pk_abcdef1"))).toEqual(["pk_abcdef1"]);
    const next = `<script>(self.__next_s=self.__next_s||[]).push(["${ME.loaderUrl}",{"data-key":"pk_nextkey1","data-api":"x"}])</script>`;
    expect(keysInPage(next)).toEqual(["pk_nextkey1"]);
    expect(keysInPage('<script src="/app.js" data-other="pk_nothere1"></script>')).toEqual([]);
  });
});
