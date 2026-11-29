import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import type {
  InfiniteData,
  QueryClient,
  QueryKey,
} from "@tanstack/react-query";
import { reset, sent, setEnv, signIn, stubFetch } from "./server-kit";
import * as queryClient from "../src/lib/query/client";

// One cache across a test, as in the browser. On a server, as here, each call would make a new one.
const real = { ...queryClient };
let cache: QueryClient | null = null;
mock.module("../src/lib/query/client", () => ({
  ...real,
  getQueryClient: () => cache ?? real.makeQueryClient(),
}));

// The real server actions run, so each change is checked down to the request it makes.
const { changes } = await import("../src/lib/query/changes");
const { Q } = await import("../src/lib/query/queries");
const { errorMessage } = await import("../src/lib/platform");

const API = "http://api.test";
const o = "org_1";
let c: QueryClient;
beforeEach(() => {
  c = cache = real.makeQueryClient();
  setEnv({ SHOWBUG_API_URL: API });
  signIn("tok_1");
});
afterEach(() => {
  c.clear();
  cache = null;
  reset();
});

/** The API holds its answer until the test gives it. */
function held() {
  let give: (res: Response) => void = () => {};
  stubFetch(() => new Promise<Response>((resolve) => (give = resolve)));
  return (res: Response) => give(res);
}
/** Until the change has reached the API: by then its guess is on screen. */
async function untilSent() {
  for (let i = 0; sent.length === 0; i++) {
    if (i > 200) throw new Error("the change never reached the API");
    await Bun.sleep(1);
  }
}
const refused = (code: string, status: number) =>
  Response.json({ error: { code } }, { status });
const stale = (key: QueryKey) => c.getQueryState(key)?.isInvalidated ?? null;

type Row = { id: string; triage: string; priority: string | null };
type Page = { sessions: Row[]; nextCursor: string | null; total: null };
const row = (id: string): Row => ({ id, triage: "new", priority: null });
const pages = (...ids: string[][]): InfiniteData<Page> => ({
  pages: ids.map((page, i) => ({
    sessions: page.map(row),
    nextCursor: i < ids.length - 1 ? `c${i}` : null,
    total: null,
  })),
  pageParams: ids.map((_, i) => (i ? `c${i - 1}` : null)),
});
const ALL = Q.sessionList(o, {}).key;
const ENDED = Q.sessionList(o, { status: "ended" }).key;
/** Each cached list, as `id:field` per session, page by page. */
const shown = (key: QueryKey, field: "triage" | "priority") =>
  c
    .getQueryData<InfiniteData<Page>>(key)!
    .pages.flatMap((p) => p.sessions.map((s) => `${s.id}:${s[field]}`));

function seedSessions() {
  c.setQueryData(Q.session(o, "s1").key, { ...row("s1"), events: [] });
  c.setQueryData(ALL, pages(["s1", "s2"], ["s3"]));
  c.setQueryData(ENDED, pages(["s3", "s1"]));
}

test("a triage change is on screen at once wherever the session is cached, and put back when the API refuses it", async () => {
  seedSessions();
  const give = held();
  const outcome = changes.updateSession(o, "s1", { triage: "resolved" });
  await untilSent();
  expect(c.getQueryData<Row>(Q.session(o, "s1").key)!.triage).toBe("resolved");
  expect(shown(ALL, "triage")).toEqual(["s1:resolved", "s2:new", "s3:new"]);
  expect(shown(ENDED, "triage")).toEqual(["s3:new", "s1:resolved"]);
  expect(sent[0]!.method).toBe("PATCH");
  expect(sent[0]!.url).toBe(`${API}/api/v1/orgs/org_1/sessions/s1`);
  expect(sent[0]!.headers.get("authorization")).toBe("Bearer tok_1");
  expect(JSON.parse(sent[0]!.body!)).toEqual({ triage: "resolved" });

  give(refused("forbidden", 403));
  expect(await outcome).toEqual({
    ok: false,
    error: errorMessage("forbidden", null),
    code: "forbidden",
  });
  expect(c.getQueryData<Row>(Q.session(o, "s1").key)!.triage).toBe("new");
  expect(shown(ALL, "triage")).toEqual(["s1:new", "s2:new", "s3:new"]);
  expect(shown(ENDED, "triage")).toEqual(["s3:new", "s1:new"]);
});

test("once the API agrees, the guess stays and the session, every list and the audit log are read again", async () => {
  seedSessions();
  c.setQueryData(Q.audit(o).key, { events: [] });
  c.setQueryData(Q.members(o).key, { members: [] });
  stubFetch(() => Response.json({ id: "s1", triage: "resolved" }));
  expect(await changes.updateSession(o, "s1", { triage: "resolved" })).toEqual({
    ok: true,
    data: { id: "s1", triage: "resolved" },
  });
  expect(shown(ALL, "triage")[0]).toBe("s1:resolved");
  for (const key of [Q.session(o, "s1").key, ALL, ENDED, Q.audit(o).key])
    expect(stale(key)).toBe(true);
  expect(stale(Q.members(o).key)).toBe(false);
});

test("a bulk change edits each chosen session on every cached page, and only those", async () => {
  seedSessions();
  const give = held();
  const outcome = changes.bulkUpdateSessions(o, ["s1", "s3"], {
    priority: "high",
  });
  await untilSent();
  expect(shown(ALL, "priority")).toEqual(["s1:high", "s2:null", "s3:high"]);
  expect(shown(ENDED, "priority")).toEqual(["s3:high", "s1:high"]);
  expect(sent[0]!.url).toBe(`${API}/api/v1/orgs/org_1/sessions/bulk`);
  expect(JSON.parse(sent[0]!.body!)).toEqual({
    ids: ["s1", "s3"],
    priority: "high",
  });
  give(Response.json({ updated: 2 }));
  expect((await outcome).ok).toBe(true);
  expect(shown(ALL, "priority")).toEqual(["s1:high", "s2:null", "s3:high"]);
});

test("a new project and its first key are cached before the page that shows them opens", async () => {
  const old = { id: "prj_1", name: "Old" };
  const key = { id: "key_1", publicKey: "pk_AbCd1234", status: "active" };
  const created = {
    id: "prj_2",
    name: "Shop",
    allowedOrigins: ["https://shop.example"],
  };
  c.setQueryData(Q.projects(o).key, { projects: [old] });
  stubFetch(() => Response.json({ ...created, keys: [key] }, { status: 201 }));
  const outcome = await changes.createProject(o, "Shop", [
    "https://shop.example",
  ]);
  expect(outcome.ok).toBe(true);
  expect(sent[0]!.url).toBe(`${API}/api/v1/orgs/org_1/projects`);
  expect(JSON.parse(sent[0]!.body!)).toEqual({
    name: "Shop",
    allowedOrigins: ["https://shop.example"],
  });
  expect(c.getQueryData(Q.project(o, "prj_2").key)).toEqual(created);
  expect(c.getQueryData(Q.keys(o, "prj_2").key)).toEqual({ keys: [key] });
  expect(c.getQueryData(Q.projects(o).key)).toEqual({
    projects: [old, created],
  });

  // A list that was never read is not made up from one project.
  c.removeQueries({ queryKey: Q.projects(o).key });
  await changes.createProject(o, "Shop", ["https://shop.example"]);
  expect(c.getQueryData(Q.projects(o).key)).toBeUndefined();
});

test("a new key is added to the list once the API has made it; a refused one changes nothing", async () => {
  const first = { id: "key_1", publicKey: "pk_AbCd1234", status: "active" };
  const second = { id: "key_2", publicKey: "pk_EfGh5678", status: "active" };
  c.setQueryData(Q.keys(o, "prj_1").key, { keys: [first] });
  stubFetch(() => refused("rate_limited", 429));
  expect((await changes.createKey(o, "prj_1", "")).ok).toBe(false);
  expect(JSON.parse(sent[0]!.body!)).toEqual({ label: null });
  expect(c.getQueryData(Q.keys(o, "prj_1").key)).toEqual({ keys: [first] });
  stubFetch(() => Response.json(second, { status: 201 }));
  expect((await changes.createKey(o, "prj_1", "Staging")).ok).toBe(true);
  expect(JSON.parse(sent[1]!.body!)).toEqual({ label: "Staging" });
  expect(c.getQueryData(Q.keys(o, "prj_1").key)).toEqual({
    keys: [first, second],
  });
});

test("a revoked key shows as revoked at once, and active again when the API refuses", async () => {
  const key = (id: string) => ({ id, status: "active", revokedAt: null });
  c.setQueryData(Q.keys(o, "prj_1").key, {
    keys: [key("key_1"), key("key_2")],
  });
  const give = held();
  const outcome = changes.revokeKey(o, "prj_1", "key_1");
  await untilSent();
  const keys = () =>
    c.getQueryData<{ keys: ReturnType<typeof key>[] }>(Q.keys(o, "prj_1").key)!
      .keys;
  expect(keys()[0]!.status).toBe("revoked");
  expect(keys()[0]!.revokedAt).toMatch(/^\d{4}-\d\d-\d\dT.*Z$/);
  expect(keys()[1]).toEqual(key("key_2"));
  expect(sent[0]!.method).toBe("DELETE");
  expect(sent[0]!.url).toBe(
    `${API}/api/v1/orgs/org_1/projects/prj_1/keys/key_1`,
  );
  give(refused("not_found", 404));
  expect(await outcome).toMatchObject({ ok: false, code: "not_found" });
  expect(keys()).toEqual([key("key_1"), key("key_2")]);
});
