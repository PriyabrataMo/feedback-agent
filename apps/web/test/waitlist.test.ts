import { afterEach, expect, mock, spyOn, test } from "bun:test";
import { reset, setEnv } from "./server-kit";

/** The waitlist's two collections, in memory. */
const db = {
  recentHits: 0,
  hits: [] as Record<string, unknown>[],
  upserts: [] as {
    filter: object;
    update: Record<string, object>;
    options: object;
  }[],
  failGetDb: null as Error | null,
  failWrite: null as Error | null,
};
mock.module("../src/lib/mongo", () => ({
  getDb: async () => {
    if (db.failGetDb) throw db.failGetDb;
    return {
      collection: () => ({
        createIndex: async () => "ok",
        countDocuments: async () => db.recentHits,
        insertOne: async (doc: Record<string, unknown>) =>
          void db.hits.push(doc),
        updateOne: async (
          filter: object,
          update: Record<string, object>,
          options: object,
        ) => {
          if (db.failWrite) throw db.failWrite;
          db.upserts.push({ filter, update, options });
        },
      }),
    };
  },
}));

const { POST } = await import("../src/app/api/waitlist/route");
const { clientIp, hashIp } = await import("../src/lib/waitlist");

afterEach(() => {
  reset();
  Object.assign(db, {
    recentHits: 0,
    hits: [],
    upserts: [],
    failGetDb: null,
    failWrite: null,
  });
});

const CHROME_MAC =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";

function signup(
  body: unknown,
  headers: Record<string, string> = {},
): Promise<Response> {
  return POST(
    new Request("http://localhost/api/waitlist", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-forwarded-for": "203.0.113.9, 10.0.0.1",
        "user-agent": CHROME_MAC,
        ...headers,
      },
      body: typeof body === "string" ? body : JSON.stringify(body),
    }),
  );
}

test("a signup is stored once per email, lowercased, with the request described and the address only hashed", async () => {
  const res = await signup(
    {
      email: " Ann@Example.COM ",
      company: " Acme ",
      role: "founder",
      workflow: "Tickets\nin Linear",
    },
    {
      "accept-language": "pt-BR,pt;q=0.9",
      "x-vercel-ip-country": "BR",
      "x-vercel-ip-country-region": "SP",
      "x-vercel-ip-city": "S%C3%A3o%20Paulo",
    },
  );
  expect(res.status).toBe(200);
  expect(await res.json()).toEqual({ ok: true });
  expect(res.headers.get("cache-control")).toBe("no-store");
  expect(db.upserts).toHaveLength(1);
  const { filter, update, options } = db.upserts[0]!;
  const ipHash = hashIp("203.0.113.9");
  expect(filter).toEqual({ email: "ann@example.com" });
  expect(options).toEqual({ upsert: true });
  expect(update.$setOnInsert).toMatchObject({
    email: "ann@example.com",
    emailDomain: "example.com",
  });
  expect(update.$inc).toEqual({ submitCount: 1 });
  expect(update.$set).toMatchObject({
    company: "Acme",
    role: "founder",
    workflow: "Tickets\nin Linear",
    source: "landing-waitlist",
    ipHash,
    request: {
      userAgent: CHROME_MAC,
      browser: "Chrome",
      os: "macOS",
      device: "desktop",
      acceptLanguage: "pt-BR,pt;q=0.9",
      country: "BR",
      region: "SP",
      city: "São Paulo",
      ipHash,
    },
  });
  expect(ipHash).toMatch(/^[0-9a-f]{32}$/);
  expect(JSON.stringify(db.upserts)).not.toContain("203.0.113.9");
});

test("an email-only signup later does not erase the details given earlier", async () => {
  expect((await signup({ email: "ann@example.com" })).status).toBe(200);
  const set = db.upserts[0]!.update.$set!;
  for (const key of ["company", "role", "workflow"])
    expect(set).not.toHaveProperty(key);
});

test("the honeypot looks like success and stores nothing", async () => {
  const res = await signup({
    email: "bot@example.com",
    website: "http://spam.example",
  });
  expect(res.status).toBe(200);
  expect(db.upserts).toHaveLength(0);
  expect(db.hits).toHaveLength(0);
});

test("a sixth signup from one address within a minute is a 429 that says when to come back", async () => {
  db.recentHits = 4;
  expect((await signup({ email: "a@example.com" })).status).toBe(200);
  expect(db.hits).toEqual([
    { ipHash: hashIp("203.0.113.9"), at: expect.any(Date) },
  ]);
  db.recentHits = 5;
  const res = await signup({ email: "b@example.com" });
  expect(res.status).toBe(429);
  expect(await res.json()).toEqual({ ok: false, error: "rate_limited" });
  expect(res.headers.get("retry-after")).toBe("60");
  expect(db.upserts).toHaveLength(1);
});

test("what is not JSON, not valid or too large is refused before anything is stored", async () => {
  const cases: [unknown, Record<string, string>, number][] = [
    [{ email: "a@example.com" }, { "content-type": "text/plain" }, 422],
    ["{not json", {}, 422],
    [{ email: "not-an-email" }, {}, 422],
    [{ email: "a@example.com", company: "Acme\nInc" }, {}, 422],
    [{ email: "a@example.com", workflow: "bell\u0007" }, {}, 422],
    [{ email: "a@example.com", role: "ceo" }, {}, 422],
    [{ email: "a@example.com", workflow: "x".repeat(601) }, {}, 422],
    [{ email: `${"a".repeat(250)}@example.com` }, {}, 422],
    [
      {
        email: "a@example.com",
        client: {
          referrer: null,
          landingPath: null,
          timezone: null,
          language: null,
          screen: null,
          viewport: null,
          dpr: 11,
          timeToSubmitMs: null,
        },
      },
      {},
      422,
    ],
    [{ email: "a@example.com", workflow: "x".repeat(4096) }, {}, 413],
    // Bytes, not characters: 1,366 euro signs are 4,098 bytes.
    [{ email: "a@example.com", workflow: "€".repeat(1366) }, {}, 413],
  ];
  for (const [body, headers, status] of cases) {
    const res = await signup(body, headers);
    expect(res.status, JSON.stringify(body).slice(0, 60)).toBe(status);
    expect((await res.json()).ok).toBe(false);
  }
  expect(
    await signup(
      { email: "a@example.com" },
      { "content-type": "Application/JSON; charset=utf-8" },
    ),
  ).toHaveProperty("status", 200);
  expect(db.upserts).toHaveLength(1);
});

test("a body over the cap is refused without reading the rest of it", async () => {
  const chunk = new Uint8Array(64 * 1024).fill(0x20);
  let pulled = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (pulled >= 8 * 1024 * 1024) return controller.close();
      pulled += chunk.byteLength;
      controller.enqueue(chunk);
    },
  });
  const res = await POST(
    new Request("http://localhost/api/waitlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
      duplex: "half",
    } as RequestInit),
  );
  expect(res.status).toBe(413);
  // A public endpoint: a caller must not be able to make the server hold megabytes it will refuse anyway.
  expect(pulled).toBeLessThanOrEqual(4 * chunk.byteLength);
});

test("storage trouble is a 502 whose log never quotes what the visitor typed", async () => {
  const logged = spyOn(console, "error").mockImplementation(() => {});
  try {
    db.failWrite = Object.assign(
      new Error('E121 validation of { email: "ann@example.com" }'),
      {
        name: "MongoServerError",
        code: 121,
      },
    );
    const res = await signup({
      email: "ann@example.com",
      company: "Secret Co",
    });
    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({ ok: false, error: "unavailable" });
    expect(logged).toHaveBeenLastCalledWith(
      "waitlist: storage unavailable",
      "MongoServerError",
    );
    expect(JSON.stringify(logged.mock.calls)).not.toMatch(
      /ann@example|Secret Co/,
    );
    // Two first submits racing on the unique email: one landed, and so did this signup.
    db.failWrite = Object.assign(new Error("E11000"), {
      name: "MongoServerError",
      code: 11000,
    });
    expect((await signup({ email: "ann@example.com" })).status).toBe(200);
    db.failWrite = null;
    db.failGetDb = new Error("MONGODB_URI is not set");
    expect((await signup({ email: "ann@example.com" })).status).toBe(502);
    expect(logged).toHaveBeenLastCalledWith(
      "waitlist: storage unavailable",
      "MONGODB_URI is not set",
    );
    db.failGetDb = null;
    setEnv({ NODE_ENV: "production", WAITLIST_IP_SALT: undefined });
    expect((await signup({ email: "ann@example.com" })).status).toBe(502);
    expect(logged).toHaveBeenLastCalledWith(
      "waitlist: storage unavailable",
      "WAITLIST_IP_SALT is not set",
    );
  } finally {
    logged.mockRestore();
  }
});

test("the visitor's address is the first forwarded entry, else X-Real-IP; it is hashed with the salt", () => {
  expect(
    clientIp(new Headers({ "x-forwarded-for": " 198.51.100.7 , 10.0.0.1" })),
  ).toBe("198.51.100.7");
  expect(clientIp(new Headers({ "x-real-ip": " 198.51.100.8 " }))).toBe(
    "198.51.100.8",
  );
  expect(
    clientIp(new Headers({ "x-forwarded-for": "", "x-real-ip": "" })),
  ).toBeNull();
  setEnv({ WAITLIST_IP_SALT: "one" });
  const one = hashIp("198.51.100.7");
  setEnv({ WAITLIST_IP_SALT: "two" });
  expect(hashIp("198.51.100.7")).not.toBe(one);
  expect(hashIp("198.51.100.7")).toBe(hashIp("198.51.100.7"));
});

test("the user agent is put in plain words", async () => {
  const seen = async (ua: string) => {
    db.upserts.length = 0;
    await signup({ email: "a@example.com" }, { "user-agent": ua });
    const { browser, os, device } = db.upserts[0]!.update.$set!
      .request as Record<string, string>;
    return `${browser}/${os}/${device}`;
  };
  expect(
    await seen(
      "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0",
    ),
  ).toBe("Edge/Windows/desktop");
  expect(
    await seen(
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
    ),
  ).toBe("Safari/iOS/mobile");
  expect(
    await seen(
      "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Safari/604.1",
    ),
  ).toBe("Safari/iOS/tablet");
  expect(
    await seen(
      "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
    ),
  ).toBe("Chrome/Android/mobile");
  expect(
    await seen(
      "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
    ),
  ).toBe("Firefox/Linux/desktop");
  expect(
    await seen(
      "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    ),
  ).toBe("Other/Other/bot");
  expect(await seen("")).toBe("Other/Other/unknown");
});

test("a location header that is not valid percent-encoding is kept as sent, cleaned and capped", async () => {
  await signup(
    { email: "a@example.com" },
    {
      "x-vercel-ip-city": "S%E3o Paulo",
      "x-vercel-ip-country-region": `%${"x".repeat(200)}`,
    },
  );
  const request = db.upserts[0]!.update.$set!.request as Record<string, string>;
  expect(request.city).toBe("S%E3o Paulo");
  expect(request.region).toBe(`%${"x".repeat(99)}`);
});
