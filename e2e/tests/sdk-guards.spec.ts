import { call, createProject, rand, type Project } from "../support/api";
import { API } from "../support/env";
import { expect, test } from "../support/fixtures";

// What stops a public key being a blank cheque, and what the realtime relay refuses, asserted on the wire: the same
// requests the widget makes, against the real API, answered as the real API answers them. No browser is needed,
// so none is used.
//
// Not covered here: the organisation's and the platform's daily ceilings (their limits are the API's settings, 200 and 500
// a day, which this suite does not lower), and the relay handing a call to a realtime provider and hanging it up
// (see the README: the stack has no provider to answer, and the API reaches OpenAI by a fixed address).

const ORIGIN = "https://shop.test";

type Answer = { status: number; body: any; headers: Headers };

/** One SDK request, as the widget sends it, from the address the API is told it came from. */
async function sdk(
  project: Project,
  path: string,
  {
    from,
    body = {},
    raw,
  }: { from?: string; body?: unknown; raw?: string } = {},
): Promise<Answer> {
  const res = await fetch(`${API}${path}`, {
    method: "POST",
    headers: {
      "x-public-key": project.publicKey,
      origin: ORIGIN,
      "content-type":
        raw === undefined ? "application/json" : "application/sdp",
      // The API sits behind a proxy in production and takes the client's address from it. Uvicorn honours the
      // header from a loopback peer, which is how a test (and only a test: the peer must be local) varies it.
      ...(from ? { "x-forwarded-for": from } : {}),
    },
    body: raw ?? JSON.stringify(body),
  });
  const text = await res.text();
  let parsed: any = text;
  try {
    parsed = JSON.parse(text);
  } catch {}
  return { status: res.status, body: parsed, headers: res.headers };
}

const limit = (
  token: string,
  orgId: string,
  project: Project,
  limits: object,
) =>
  call(`/orgs/${orgId}/projects/${project.id}`, {
    token,
    method: "PATCH",
    body: { limits },
  });

test.describe("session limits", () => {
  test("a project's hourly cap refuses the next session, counts ended ones, and leaves other projects alone @local", async ({
    owner,
  }) => {
    const { org, user } = owner;
    const capped = await createProject(user.token, org.id, "Capped", [ORIGIN]);
    const other = await createProject(user.token, org.id, "Other", [ORIGIN]);
    await limit(user.token, org.id, capped, { max_sessions_per_hour: 2 });

    const first = await sdk(capped, "/sessions");
    expect(first.status).toBe(201);
    const second = await sdk(capped, "/sessions");
    expect(second.status).toBe(201);
    // Ending a session does not give its place back: the cap is on how many start in an hour.
    expect(
      (await sdk(capped, `/sessions/${first.body.sessionId}/end`)).status,
    ).toBe(200);

    const third = await sdk(capped, "/sessions");
    expect(third.status).toBe(429);
    expect(third.body).toEqual({ error: "rate_limited" });

    // Refused starts leave nothing behind: only the two real sessions exist.
    const listed = await call<{ sessions: { id: string }[] }>(
      `/orgs/${org.id}/sessions?project=${capped.id}`,
      { token: user.token },
    );
    expect(listed.sessions.map((s) => s.id).sort()).toEqual(
      [first.body.sessionId, second.body.sessionId].sort(),
    );

    expect((await sdk(other, "/sessions")).status).toBe(201); // its own count
  });

  test("a project's per-address cap stops one visitor, not the next @local", async ({
    owner,
  }) => {
    const { org, user } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    await limit(user.token, org.id, project, { max_sessions_per_ip_hour: 2 });
    // Documentation addresses (RFC 5737), made up per run so a rerun never meets an earlier run's count.
    const visitor = `203.0.113.${1 + (Number.parseInt(rand(), 16) % 250)}`;
    const neighbour = `198.51.100.${1 + (Number.parseInt(rand(), 16) % 250)}`;

    expect((await sdk(project, "/sessions", { from: visitor })).status).toBe(
      201,
    );
    expect((await sdk(project, "/sessions", { from: visitor })).status).toBe(
      201,
    );
    const refused = await sdk(project, "/sessions", { from: visitor });
    expect(refused.status).toBe(429);
    expect(refused.body).toEqual({ error: "ip_limited" });

    // Another address has its own slots; a loopback caller (the dev stack's own) is not limited by address at all.
    expect((await sdk(project, "/sessions", { from: neighbour })).status).toBe(
      201,
    );
    for (let i = 0; i < 3; i++) {
      expect((await sdk(project, "/sessions")).status).toBe(201);
    }
  });
});

test.describe("the realtime relay", () => {
  test("a session started without a provider key is told there is nothing to connect to @local", async ({
    owner,
  }) => {
    const { org, user } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    const started = await sdk(project, "/sessions");
    expect(started.status).toBe(201);
    expect(started.body.realtime).toMatchObject({
      provider: "mock",
      connectUrl: "", // the widget greets with the browser's own voice instead
    });
  });

  test("it refuses what is not an offer, a second call, a missing session and an ended one @local", async ({
    owner,
  }) => {
    const { org, user } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    const id = (await sdk(project, "/sessions")).body.sessionId as string;
    const offer = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\n";
    const relay = (session: string, raw: string) =>
      sdk(project, `/sessions/${session}/realtime`, { raw });

    await test.step("something that is not an SDP offer is refused and costs the session nothing", async () => {
      const bad = await relay(id, "hello");
      expect(bad.status).toBe(400);
      expect(bad.body).toEqual({ error: "bad_request" });
    });

    await test.step("a session gets one call, and a failed one is not retried", async () => {
      // With no provider configured the call cannot be made (502), and that attempt is the session's one.
      const first = await relay(id, offer);
      expect(first.status).toBe(502);
      expect(first.body).toEqual({ error: "realtime_unavailable" });
      const second = await relay(id, offer);
      expect(second.status).toBe(409);
      expect(second.body).toEqual({ error: "already_connected" });
    });

    await test.step("a session that does not exist, or has ended, gets no call", async () => {
      const missing = await relay("ses_0000000000000000", offer);
      expect(missing.status).toBe(404);

      const ended = (await sdk(project, "/sessions")).body.sessionId as string;
      expect((await sdk(project, `/sessions/${ended}/end`)).status).toBe(200);
      const late = await relay(ended, offer);
      expect(late.status).toBe(409);
      expect(late.body).toEqual({ error: "session_ended" });
    });

    await test.step("another project's key cannot reach the session", async () => {
      const stranger = await createProject(user.token, org.id, "Other", [
        ORIGIN,
      ]);
      const mine = (await sdk(project, "/sessions")).body.sessionId as string;
      const answer = await sdk(stranger, `/sessions/${mine}/realtime`, {
        raw: offer,
      });
      expect(answer.status).toBe(404);
    });
  });
});
