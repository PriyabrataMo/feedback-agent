import { afterEach, expect, test } from "bun:test";
import { reset, sent, stubFetch } from "./server-kit";
import { messageFor } from "../src/lib/platform";
import { ApiError, fetchApi } from "../src/lib/query/fetcher";

afterEach(reset);

/** What fetchApi threw, as its parts. */
async function failure(run: () => Promise<unknown>) {
  try {
    await run();
  } catch (error) {
    if (!(error instanceof ApiError)) return error;
    return { status: error.status, code: error.code, message: error.message };
  }
  throw new Error("nothing was thrown");
}

test("a read goes to the site's own pass-through, with the cookie and the caller's signal", async () => {
  stubFetch(() => Response.json({ user: { id: "usr_1" } }));
  const { signal } = new AbortController();
  expect(await fetchApi("/me", signal)).toEqual({ user: { id: "usr_1" } });
  expect(sent[0]!.url).toBe("/api/bff/v1/me");
  expect(sent[0]!.init.credentials).toBe("same-origin");
  expect(sent[0]!.init.signal).toBe(signal);
  expect(Object.fromEntries(sent[0]!.headers)).toEqual({
    accept: "application/json",
  });
});

test("a refusal is an ApiError with its code, in the server's words or else the site's", async () => {
  for (const [status, body, code, message] of [
    [
      403,
      { error: { code: "forbidden", message: "Ask an owner." } },
      "forbidden",
      "Ask an owner.",
    ],
    [
      404,
      { error: { code: "not_found" } },
      "not_found",
      messageFor("not_found"),
    ],
    [400, {}, "internal", messageFor("internal")],
    [502, "<html>", "internal", messageFor("internal")],
  ] as const) {
    stubFetch(() =>
      typeof body === "string"
        ? new Response(body, { status })
        : Response.json(body, { status }),
    );
    expect(await failure(() => fetchApi("/orgs/o/members"))).toEqual({
      status,
      code,
      message,
    });
  }
});

test("a network failure is api_unreachable, but a cancelled read stays a cancellation", async () => {
  stubFetch(() => {
    throw new TypeError("Failed to fetch");
  });
  expect(await failure(() => fetchApi("/me"))).toEqual({
    status: 503,
    code: "api_unreachable",
    message: messageFor("api_unreachable"),
  });
  const controller = new AbortController();
  controller.abort();
  const aborted = new DOMException("The operation was aborted.", "AbortError");
  stubFetch(() => {
    throw aborted;
  });
  // React Query drops a cancelled read quietly; an ApiError would show as a failure.
  expect(await failure(() => fetchApi("/me", controller.signal))).toBe(aborted);
});
