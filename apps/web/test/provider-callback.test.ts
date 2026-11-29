import { afterEach, expect, test } from "bun:test";
import { NextRequest } from "next/server";
import { reset, sent, setEnv, signIn, stubFetch } from "./server-kit";
import { safeNext } from "../src/lib/platform";

const route = await import("../src/app/integrations/callback/[provider]/route");

const API = "http://api.test";
afterEach(reset);

const back = (provider: string, query: string) => {
  setEnv({ SHOWBUG_API_URL: API });
  return route.GET(
    new NextRequest(
      `http://internal:3000/integrations/callback/${provider}${query}`,
    ),
    { params: Promise.resolve({ provider }) },
  );
};
const answer = (body: unknown, status = 200) =>
  stubFetch(() => Response.json(body, { status }));

test("back from a provider without a session: sign in, then carry on here, and nothing is sent", async () => {
  answer({});
  const res = await back("linear", "?code=abc&state=st_1");
  expect(res.status).toBe(307);
  const location = res.headers.get("location")!;
  // Relative, so the browser keeps the host its cookie belongs to.
  expect(location).toBe(
    "/login?next=%2Fintegrations%2Fcallback%2Flinear%3Fcode%3Dabc%26state%3Dst_1",
  );
  const next = new URL(location, "https://app.example").searchParams.get(
    "next",
  )!;
  expect(safeNext(next)).toBe(
    "/integrations/callback/linear?code=abc&state=st_1",
  );
  expect(sent).toHaveLength(0);
});

test("the API finishes a Linear sign-in, and the visitor is back on the project they started from", async () => {
  signIn("tok_1");
  answer({ orgId: "org_1", projectId: "prj_1", connectionId: "con_1" });
  const res = await back("linear", "?code=abc&state=st_1");
  expect(res.headers.get("location")).toBe(
    "/dashboard/org_1/projects/prj_1/integrations?connection=con_1&notice=connected",
  );
  expect(sent).toHaveLength(1);
  expect(sent[0]!.url).toBe(`${API}/api/v1/integrations/oauth/complete`);
  expect(sent[0]!.method).toBe("POST");
  expect(sent[0]!.headers.get("authorization")).toBe("Bearer tok_1");
  expect(JSON.parse(sent[0]!.body!)).toEqual({
    provider: "linear",
    state: "st_1",
    code: "abc",
  });
});

test("a GitHub App installation started from settings goes back to settings", async () => {
  signIn("tok_1");
  answer({ orgId: "org_1", projectId: null, connectionId: "con_2" });
  const res = await back(
    "github",
    "?installation_id=123&setup_action=install&state=st_2",
  );
  expect(res.headers.get("location")).toBe(
    "/dashboard/org_1/settings/integrations?notice=connected",
  );
  expect(JSON.parse(sent[0]!.body!)).toEqual({
    provider: "github",
    state: "st_2",
    code: "",
    installationId: "123",
    setupAction: "install",
  });
});

test("ids in the API's answer are encoded into the address", async () => {
  signIn("tok_1");
  answer({ orgId: "org/1", projectId: "p?x", connectionId: "c&d" });
  const res = await back("linear", "?code=abc&state=st_1");
  expect(res.headers.get("location")).toBe(
    "/dashboard/org%2F1/projects/p%3Fx/integrations?connection=c%26d&notice=connected",
  );
});

test("a provider that refused sends the visitor back without asking the API", async () => {
  signIn("tok_1");
  answer({});
  const res = await back("linear", "?error=access_denied&state=st_1");
  expect(res.headers.get("location")).toBe(
    "/dashboard?notice=provider_refused",
  );
  expect(sent).toHaveLength(0);
});

test("the API's refusal is the notice, encoded; an answer it cannot read is the provider's", async () => {
  signIn("tok_1");
  const notice = async () =>
    new URL(
      (await back("linear", "?code=abc&state=st_1")).headers.get("location")!,
      "https://app.example",
    );
  answer({ error: { code: "oauth_state" } }, 400);
  expect((await notice()).href).toBe(
    "https://app.example/dashboard?notice=oauth_state",
  );
  answer({ error: "a&b=c" }, 400);
  const odd = await notice();
  expect(odd.pathname).toBe("/dashboard");
  expect([...odd.searchParams]).toEqual([["notice", "a&b=c"]]);
  stubFetch(() => {
    throw new TypeError("fetch failed");
  });
  expect((await notice()).searchParams.get("notice")).toBe("api_unreachable");
  stubFetch(() => new Response("<html>"));
  expect((await notice()).searchParams.get("notice")).toBe(
    "provider_unavailable",
  );
});
