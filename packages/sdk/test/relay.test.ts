import { afterEach, describe, expect, test } from "bun:test";
import { relayExchange } from "../src/realtime/relay";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

type Seen = { url: string; init: RequestInit };
function answer(res: Response): Seen[] {
  const seen: Seen[] = [];
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    seen.push({ url, init });
    return res;
  }) as unknown as typeof fetch;
  return seen;
}
const options = {
  apiBase: "https://api.example.com",
  publicKey: "pk_live_abc",
  timeoutMs: 1000,
};

describe("relayExchange", () => {
  test("posts the offer to the API with the public key, and no credential of the provider's", async () => {
    const seen = answer(new Response("v=0 answer", { status: 201 }));
    const marked: string[] = [];
    const exchange = relayExchange({
      ...options,
      connectUrl: "/api/v1/sessions/ses_1/realtime",
      markOwn: (url) => marked.push(url),
    });
    expect(await exchange("v=0 offer")).toBe("v=0 answer");
    expect(seen).toHaveLength(1);
    expect(seen[0].url).toBe(
      "https://api.example.com/api/v1/sessions/ses_1/realtime",
    );
    expect(seen[0].init.method).toBe("POST");
    expect(seen[0].init.body).toBe("v=0 offer");
    expect(seen[0].init.headers).toEqual({
      "Content-Type": "application/sdp",
      "X-Public-Key": "pk_live_abc",
    });
    expect(marked).toEqual([seen[0].url]); // kept out of the page's diagnostics
  });

  test("a full URL is used as it is", async () => {
    const seen = answer(new Response("v=0", { status: 201 }));
    await relayExchange({
      ...options,
      connectUrl: "https://relay.example.com/call",
    })("v=0");
    expect(seen[0].url).toBe("https://relay.example.com/call");
  });

  test("a refusal carries its status, so the page knows why", async () => {
    answer(new Response("{}", { status: 409 }));
    const exchange = relayExchange({ ...options, connectUrl: "/x" });
    const failure = await exchange("v=0").catch((error) => error);
    expect(failure.status).toBe(409);
    expect(failure.message).toContain("409");
  });
});
