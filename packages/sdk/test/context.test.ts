import { afterEach, describe, expect, test } from "bun:test";
import { subscribeDiagnostics } from "../src/context";
import { BLOCK_SELECTOR, MASK_TEXT_SELECTOR } from "../src/privacy";
import type { DiagnosticEvent, NetworkEntry } from "../src/types";
import {
  LEVELS,
  type Page,
  h,
  openPage,
  parseSelectors,
  settle,
} from "./fake-page";

/** The click targets whose text is kept (context.ts). */
const SMALL_TARGETS = "button,a,label,summary,[role=button]";

let page: Page | undefined;
const open = (options?: Parameters<typeof openPage>[0]) =>
  (page = openPage(options));
afterEach(() => {
  page?.close();
  page = undefined;
});

const messages = (p: Page) => p.getContext().consoleLogs.map((e) => e.message);

describe("the fake DOM", () => {
  test("matches the SDK's privacy selectors as a browser would", () => {
    const blocked = (attrs: Record<string, string>) =>
      h("div", attrs).matches(BLOCK_SELECTOR);
    expect(blocked({ "data-private": "" })).toBe(true);
    expect(blocked({ "data-showbug-block": "" })).toBe(true);
    expect(blocked({ "data-showbug-mask": "" })).toBe(false);
    expect(blocked({})).toBe(false);

    const masked = (attrs: Record<string, string>) =>
      h("div", attrs).matches(MASK_TEXT_SELECTOR);
    expect(masked({ "data-showbug-mask": "" })).toBe(true);
    for (const value of [
      "",
      "true",
      "TRUE",
      "plaintext-only",
      "Plaintext-Only",
    ])
      expect(masked({ contenteditable: value })).toBe(true);
    expect(masked({ contenteditable: "false" })).toBe(false);
    expect(masked({ contenteditable: "true", "data-showbug-unmask": "" })).toBe(
      false,
    );
    expect(masked({ "data-private": "" })).toBe(false);

    const small = (tag: string, attrs: Record<string, string> = {}) =>
      h(tag, attrs).matches(SMALL_TARGETS);
    for (const tag of ["button", "a", "label", "summary", "BUTTON"])
      expect(small(tag)).toBe(true);
    expect(small("div", { role: "button" })).toBe(true);
    expect(small("div", { role: "link" })).toBe(false);
    expect(small("span")).toBe(false);

    // closest() tries the element itself, then each ancestor; querySelector() only descendants.
    const inner = h("span");
    const outer = h("div", { "data-private": "" }, h("p", {}, inner));
    expect(inner.closest(BLOCK_SELECTOR)).toBe(outer);
    expect(outer.closest(BLOCK_SELECTOR)).toBe(outer);
    expect(h("b").closest(BLOCK_SELECTOR)).toBeNull();
    expect(outer.querySelector("span")).toBe(inner);
    expect(outer.querySelector("[data-private]")).toBeNull();
  });

  test("refuses selectors it does not understand, so a new one cannot slip through", () => {
    for (const selector of [
      "div > a",
      "div a",
      ":is(a, b)",
      "[a~=b]",
      "a:hover",
      "#id",
      ".name",
      "*",
      "",
    ])
      expect(() => parseSelectors(selector)).toThrow("does not understand");
  });
});

describe("console", () => {
  test("every level is recorded, and the page's console still gets the same arguments", () => {
    const p = open();
    const payload = { n: 1 };
    for (const level of LEVELS) console[level](`${level} message`, payload);

    for (const level of LEVELS) {
      expect(p.host[level]).toHaveLength(1);
      expect(p.host[level][0][0]).toBe(`${level} message`);
      expect(p.host[level][0][1]).toBe(payload);
    }
    const { consoleLogs, consoleErrors } = p.getContext();
    expect(consoleLogs.map((e) => [e.level, e.message])).toEqual(
      LEVELS.map((level) => [level, `${level} message {"n":1}`]),
    );
    for (const entry of consoleLogs) expect(entry.at).toBeNumber();
    // Errors are the subset worth a ticket: everything but debug, log and info.
    expect(consoleErrors.map((e) => e.level)).toEqual(["warn", "error"]);
  });

  test("an Error is recorded as its stack, or its message without one", () => {
    const p = open();
    console.error("failed:", new Error("kaput"));
    const bare = new Error("no stack");
    bare.stack = undefined;
    console.error(bare);

    const [withStack, withoutStack] = messages(p);
    expect(withStack).toStartWith("failed: Error: kaput\n    at ");
    expect(withoutStack).toBe("no stack");
  });

  test("values are serialized safely: circular, deep, wide, bigint and the rest", () => {
    const p = open();
    const loop: Record<string, unknown> = { name: "loop" };
    loop.self = loop;
    console.log(loop);
    console.log({ l1: { l2: { l3: { l4: { l5: "deep" } } } } });
    console.log([[[[["deep"]]]]]);
    console.log(Array.from({ length: 120 }, () => ({})));
    console.log({ big: 9007199254740993n });
    console.log(7n, undefined, null, 3, true, Symbol("s"), () => 1);

    const [circular, deep, deepArray, wide, big, rest] = messages(p);
    expect(circular).toBe('{"name":"loop","self":"[Circular]"}');
    // Depth 0 is the argument itself; below depth 3 only the kind is kept.
    expect(deep).toBe('{"l1":{"l2":{"l3":{"l4":"[Object]"}}}}');
    expect(deepArray).toBe('[[[["[Array]"]]]]');
    // At most 100 objects per argument, the argument included.
    const items = JSON.parse(wide);
    expect(items).toHaveLength(120);
    expect(items.slice(0, 99)).toEqual(Array(99).fill({}));
    expect(items.slice(99)).toEqual(Array(21).fill("[Truncated]"));
    expect(big).toBe('{"big":"9007199254740993"}');
    expect(rest).toBe('"7" undefined null 3 true Symbol(s) () => 1');
  });

  test("keys that name secrets are redacted at any depth", () => {
    const p = open();
    console.log({
      user: "ana",
      password: "hunter2",
      profile: {
        authToken: "t-1",
        apiKey: "k-1",
        "api-key": "k-2",
        api_key: "k-3",
        passwd: "p",
      },
      headers: {
        Authorization: "Basic YWxhZGRpbg==",
        Cookie: "sid=1",
        "X-Request-Id": "keep",
      },
      payment: {
        creditCard: "x",
        card_number: "y",
        cvv: "1",
        cvc: "2",
        iban: "DE89",
        ssn: "078",
      },
      clientSecret: "s",
    });
    const R = "[REDACTED]";
    expect(JSON.parse(messages(p)[0])).toEqual({
      user: "ana",
      password: R,
      profile: { authToken: R, apiKey: R, "api-key": R, api_key: R, passwd: R },
      headers: { Authorization: R, Cookie: R, "X-Request-Id": "keep" },
      payment: {
        creditCard: R,
        card_number: R,
        cvv: R,
        cvc: R,
        iban: R,
        ssn: R,
      },
      clientSecret: R,
    });
  });

  test("secrets in text are redacted: bearer tokens, JWTs, emails, key=value pairs and card numbers", () => {
    const p = open();
    const cases: [unknown, string][] = [
      ["retry with Bearer abc.def-123 failed", "retry with [REDACTED] failed"],
      [
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl ok",
        "jwt [REDACTED] ok",
      ],
      [
        "invite sent to jane.doe+qa@example.co.uk today",
        "invite sent to [REDACTED] today",
      ],
      ["login password=hunter2 rejected", "login [REDACTED] rejected"],
      ["set token=abc123;path=/", "set [REDACTED];path=/"],
      ["API_KEY: sk_live_42 loaded", "[REDACTED] loaded"],
      ["paid with 4242 4242 4242 4242 today", "paid with [REDACTED] today"],
      [
        { note: "card 4242424242424242 on file" },
        '{"note":"card [REDACTED] on file"}',
      ],
    ];
    for (const [arg] of cases) console.log(arg);
    expect(messages(p)).toEqual(cases.map(([, expected]) => expected));
  });

  test("a message is cut to 1,000 characters, and so is each string inside a value", () => {
    const p = open();
    console.log("x".repeat(5000));
    console.log({ s: "y".repeat(5000) });
    console.log("a".repeat(600), "b".repeat(600));

    const [long, nested, joined] = messages(p);
    expect(long).toBe("x".repeat(1000));
    expect(nested).toBe(`{"s":"${"y".repeat(1000)}"}`.slice(0, 1000));
    expect(joined).toBe(`${"a".repeat(600)} ${"b".repeat(399)}`);
  });

  test("a hostile argument never breaks the page's console", () => {
    const p = open();
    const throwingToJson = {
      toJSON() {
        throw new Error("no json");
      },
    };
    const throwingGetter = {
      get boom() {
        throw new Error("getter");
      },
    };
    const bare = Object.create(null);
    bare.toJSON = () => {
      throw new Error("no json");
    };
    const { proxy: revoked, revoke } = Proxy.revocable({}, {});
    revoke();
    const hostile = [throwingToJson, throwingGetter, bare, revoked];

    for (const arg of hostile)
      expect(() => console.log("value:", arg)).not.toThrow();
    // The page's console got every call, with the very same arguments...
    expect(p.host.log).toHaveLength(hostile.length);
    p.host.log.forEach((args, i) => expect(args[1]).toBe(hostile[i]));
    // ...and what could be described was.
    expect(messages(p).slice(0, 3)).toEqual([
      "value: [object Object]",
      "value: [object Object]",
      "value: [Unserializable]",
    ]);
  });

  test("uncaught errors and unhandled rejections are recorded as errors", () => {
    const p = open();
    dispatchEvent(
      new ErrorEvent("error", {
        message: "TypeError: cart is undefined",
        filename: "https://cdn.shop.example/app.js?v=42#L1",
        lineno: 87,
      }),
    );
    const rejectWith = (reason: unknown) => {
      const event = new Event("unhandledrejection");
      Object.defineProperty(event, "reason", { value: reason });
      dispatchEvent(event);
    };
    rejectWith({ code: 503, token: "t-1" });
    rejectWith(new Error("request aborted"));

    const { consoleErrors, consoleLogs } = p.getContext();
    expect(consoleErrors.map((e) => e.level)).toEqual([
      "uncaught",
      "unhandledrejection",
      "unhandledrejection",
    ]);
    const [uncaught, rejected, rejectedError] = consoleErrors;
    // The script's address is masked like any other.
    expect(uncaught.message).toBe(
      "TypeError: cart is undefined (https://cdn.shop.example/app.js:87)",
    );
    expect(rejected.message).toBe('{"code":503,"token":"[REDACTED]"}');
    expect(rejectedError.message).toStartWith("Error: request aborted\n");
    expect(consoleLogs).toEqual(consoleErrors);
  });
});

describe("network", () => {
  const brief = (entries: NetworkEntry[]) =>
    entries.map(({ type, method, url, status }) => ({
      type,
      method,
      url,
      status,
    }));

  test("fetch: method, status and masked address for a string, a URL or a Request", async () => {
    const p = open();
    const response = new Response(null, { status: 201 });
    p.respond(() => response);

    expect(await fetch("/api/orders?email=jane@example.com#top")).toBe(
      response,
    );
    await fetch(new URL("https://api.partner.example/v2/items?page=2"), {
      method: "post",
    });
    await fetch(
      new Request("https://shop.example/api/cart", { method: "PUT" }),
    );
    await fetch(
      new Request("https://shop.example/api/cart", { method: "PUT" }),
      {
        method: "delete",
      },
    );

    const { networkRequests } = p.getContext();
    expect(brief(networkRequests)).toEqual([
      {
        type: "fetch",
        method: "GET",
        url: "https://shop.example/api/orders",
        status: 201,
      },
      {
        type: "fetch",
        method: "POST",
        url: "https://api.partner.example/v2/items",
        status: 201,
      },
      {
        type: "fetch",
        method: "PUT",
        url: "https://shop.example/api/cart",
        status: 201,
      },
      {
        type: "fetch",
        method: "DELETE",
        url: "https://shop.example/api/cart",
        status: 201,
      },
    ]);
    for (const entry of networkRequests) {
      expect(Number.isInteger(entry.durationMs)).toBe(true);
      expect(entry.durationMs).toBeGreaterThanOrEqual(0);
      expect(entry.at).toBeNumber();
    }
    // The page's own fetch got exactly what the page passed.
    expect(p.fetched[0].input).toBe("/api/orders?email=jane@example.com#top");
    expect(p.fetched[1].init).toEqual({ method: "post" });
  });

  test("a rejected fetch is recorded with status 0, and the page still gets its error", async () => {
    const p = open();
    const failure = new TypeError("Failed to fetch");
    p.respond(() => {
      throw failure;
    });

    await expect(fetch("/api/pay")).rejects.toBe(failure);
    const { networkRequests, failedRequests } = p.getContext();
    expect(brief(networkRequests)).toEqual([
      {
        type: "fetch",
        method: "GET",
        url: "https://shop.example/api/pay",
        status: 0,
      },
    ]);
    expect(failedRequests).toEqual(networkRequests);
  });

  test("failed requests are those with status 0 or 400 and above", async () => {
    const p = open();
    for (const status of [200, 204, 304, 399, 400, 404, 500, 503]) {
      p.respond(() => new Response(null, { status }));
      await fetch(`/api/status/${status}`);
    }
    const { networkRequests, failedRequests } = p.getContext();
    expect(networkRequests).toHaveLength(8);
    expect(failedRequests.map((e) => e.status)).toEqual([400, 404, 500, 503]);
  });

  test("addresses are masked: no query, a route hash without its query, no card numbers or credentials", async () => {
    const p = open();
    const long = `/files/${"a".repeat(400)}`;
    const cases: [string, string][] = [
      [
        "https://shop.example/app#/orders/42?tab=items",
        "https://shop.example/app#/orders/42",
      ],
      ["https://shop.example/app#!/a/b", "https://shop.example/app#!/a/b"],
      ["https://shop.example/help#refunds", "https://shop.example/help"],
      [
        "/cards/4242424242424242/verify?cvc=123",
        "https://shop.example/cards/[REDACTED]/verify",
      ],
      [
        "https://ana:hunter2@api.partner.example/v1/me",
        "https://api.partner.example/v1/me",
      ],
      [long, `https://shop.example${long}`.slice(0, 300)],
    ];
    for (const [url] of cases) await fetch(url);
    expect(p.getContext().networkRequests.map((e) => e.url)).toEqual(
      cases.map(([, masked]) => masked),
    );
  });

  test("XHR: method, masked address and status, once the request ends", () => {
    const p = open();
    const xhr = p.newXhr();
    xhr.open("post", "/api/upload?token=abc");
    xhr.send("payload");
    expect(p.getContext().networkRequests).toEqual([]); // not before it ends

    xhr.finish(201);
    xhr.dispatchEvent(new Event("loadend")); // one request, however many loadends
    expect(brief(p.getContext().networkRequests)).toEqual([
      {
        type: "xhr",
        method: "POST",
        url: "https://shop.example/api/upload",
        status: 201,
      },
    ]);
    // The page's XHR got the page's own arguments.
    expect(xhr.opened?.slice(0, 2)).toEqual(["post", "/api/upload?token=abc"]);
    expect(xhr.sent).toEqual([["payload"]]);

    // A synchronous request with credentials and a URL object, on the same XHR.
    const address = new URL("https://api.partner.example/v1/x?y=1");
    xhr.open("GET", address, false, "ana", "pw");
    expect(xhr.opened).toEqual(["GET", address, false, "ana", "pw"]);
    xhr.send();
    xhr.finish(404);
    expect(brief(p.getContext().failedRequests)).toEqual([
      {
        type: "xhr",
        method: "GET",
        url: "https://api.partner.example/v1/x",
        status: 404,
      },
    ]);
    expect(p.getContext().networkRequests).toHaveLength(2);
  });

  test("an XHR send that throws is recorded once with status 0, and the page still gets its error", () => {
    const p = open();
    const xhr = p.newXhr();
    const failure = new DOMException("Failed to load", "NetworkError");
    xhr.failSend = failure;
    xhr.open("GET", "https://api.partner.example/v1/sync", false);

    let thrown: unknown;
    try {
      xhr.send();
    } catch (error) {
      thrown = error;
    }
    expect(thrown).toBe(failure);
    // Recorded at once: a synchronous request that fails fires no loadend.
    const failed = [
      {
        type: "xhr",
        method: "GET",
        url: "https://api.partner.example/v1/sync",
        status: 0,
      },
    ];
    expect(brief(p.getContext().failedRequests)).toEqual(failed);
    xhr.finish(0); // and a loadend after all is not a second request
    expect(brief(p.getContext().networkRequests)).toEqual(failed);
  });

  test("an XHR that was never opened goes straight to the page's send", () => {
    const p = open();
    const xhr = p.newXhr();
    expect(() => xhr.send()).toThrow("OPENED"); // the page's own error
    expect(p.askedOwn).toEqual([]);
    expect(p.getContext().networkRequests).toEqual([]);
  });
});

describe("the SDK's own requests", () => {
  test("the predicate is asked about the absolute address, query included", async () => {
    const p = open();
    await fetch("/api/items?page=2");
    await fetch(new Request("https://api.partner.example/v1/a?b=c"));
    const xhr = p.newXhr();
    xhr.open("GET", "../v1/x?y=1");
    xhr.send();
    xhr.finish(200);
    expect(p.askedOwn).toEqual([
      "https://shop.example/api/items?page=2",
      "https://api.partner.example/v1/a?b=c",
      "https://shop.example/v1/x?y=1",
    ]);
  });

  test("own requests are never recorded nor sent to diagnostics, even when they fail", async () => {
    const p = open({
      own: (url) => url.startsWith("https://api.showbug.example/api/v1/"),
    });
    await fetch("https://api.showbug.example/api/v1/sessions", {
      method: "POST",
    });
    const failure = new TypeError("Failed to fetch");
    p.respond(() => {
      throw failure;
    });
    await expect(
      fetch("https://api.showbug.example/api/v1/sessions/ses_1/end"),
    ).rejects.toBe(failure);
    p.respond(() => new Response(null, { status: 200 }));

    const upload = p.newXhr();
    upload.open("PUT", "https://api.showbug.example/api/v1/storage/chunk-1");
    upload.send("chunk");
    upload.finish(500);
    expect(upload.sent).toEqual([["chunk"]]); // still sent, just not recorded

    await fetch("https://shop.example/api/cart");
    const { networkRequests, failedRequests } = p.getContext();
    expect(networkRequests.map((e) => e.url)).toEqual([
      "https://shop.example/api/cart",
    ]);
    expect(failedRequests).toEqual([]);
    expect(
      p.diagnostics
        .filter((d) => d.kind === "network")
        .map((d) => (d.entry as NetworkEntry).url),
    ).toEqual(["https://shop.example/api/cart"]);
  });
});

describe("clicks", () => {
  test("a click records a short selector, the target's text and the masked page address", () => {
    const p = open();
    const save = h(
      "button",
      { id: "save", "data-testid": "save-order" },
      "  Save order  ",
    );
    h("main", {}, h("form", {}, save));
    p.click(save);
    expect(p.getContext().clicks).toEqual([
      {
        selector: "button#save[data-testid=save-order]",
        text: "Save order",
        // The page's query is dropped; its route hash is kept without its own query.
        url: "https://shop.example/checkout#/pay",
        at: expect.any(Number),
      },
    ]);
  });

  test("the selector climbs at most four elements, and stops at the first id", () => {
    const p = open();
    const deep = h("span", {}, "x");
    h("main", {}, h("section", {}, h("div", {}, h("div", {}, deep))));
    const row = h("a", {}, "Open");
    h(
      "div",
      { id: "app" },
      h("ul", {}, h("li", { "data-testid": "row-3" }, row)),
    );
    const near = h("a", {}, "Edit");
    h("main", {}, h("div", { id: "panel" }, h("p", {}, near)));

    for (const target of [deep, row, near]) p.click(target);
    expect(p.getContext().clicks.map((c) => c.selector)).toEqual([
      "section > div > div > span",
      "div#app > ul > li[data-testid=row-3] > a",
      "div#panel > p > a",
    ]);
  });

  test("text is kept only for buttons, links, labels, summaries and role=button, redacted and cut to 60", () => {
    const p = open();
    const inButton = h("span", {}, "Pay now");
    h("button", {}, inButton, " (secure)");
    const targets = [
      h("div", {}, "Order total 42"),
      inButton, // inside a button: its own text, not the button's
      h("a", {}, "Email jane@example.com"),
      h("label", {}, "Remember me"),
      h("summary", {}, "Details"),
      h("div", { role: "button" }, "x".repeat(80)),
      h("button", {}, "Card 4242 4242 4242 4242"),
    ];
    for (const target of targets) p.click(target);
    expect(p.getContext().clicks.map((c) => c.text)).toEqual([
      "",
      "Pay now",
      "Email [REDACTED]",
      "Remember me",
      "Details",
      "x".repeat(60),
      "Card [REDACTED]",
    ]);
  });

  test("nothing is recorded inside a blocked, masked or editable element", () => {
    const p = open();
    const inside = (attrs: Record<string, string>) => {
      const target = h("button", {}, "Secret");
      h("div", attrs, h("p", {}, target));
      return target;
    };
    const hiding: Record<string, string>[] = [
      { "data-private": "" },
      { "data-showbug-block": "" },
      { "data-showbug-mask": "" },
      { contenteditable: "" },
      { contenteditable: "true" },
      { contenteditable: "TRUE" },
      { contenteditable: "plaintext-only" },
    ];
    for (const attrs of hiding) p.click(inside(attrs));
    p.click(h("button", { "data-private": "" }, "Itself"));
    expect(p.getContext().clicks).toEqual([]);

    // An editor that opted out, or is switched off, is an ordinary element.
    p.click(inside({ contenteditable: "true", "data-showbug-unmask": "" }));
    p.click(inside({ contenteditable: "false" }));
    expect(p.getContext().clicks.map((c) => c.text)).toEqual([
      "Secret",
      "Secret",
    ]);
  });

  test("a click on something that is not an element is ignored", () => {
    const p = open();
    p.click(null);
    p.click({ tagName: "BUTTON", textContent: "Pay" });
    dispatchEvent(new Event("click")); // the window itself
    expect(p.getContext().clicks).toEqual([]);
  });

  test("clicks are taken in the capture phase, before the page can stop them", () => {
    const p = open();
    expect(p.listeners.filter((l) => l.type === "click")).toEqual([
      {
        type: "click",
        listener: expect.any(Function),
        options: { capture: true },
      },
    ]);
  });
});

describe("navigations", () => {
  test("route changes are recorded with masked addresses and the page's title", async () => {
    const p = open();
    p.document.title = "Order 42";
    history.pushState({}, "", "/orders/42?ref=mail");
    // Only the query differs once masked: not a navigation.
    history.replaceState({}, "", "/orders/42?ref=other");
    await settle();
    expect(p.getContext().navigations).toEqual([
      {
        url: "https://shop.example/orders/42",
        from: "https://shop.example/checkout#/pay",
        title: "Order 42",
        at: expect.any(Number),
      },
    ]);
  });
});

describe("buffers", () => {
  test("every buffer keeps only its newest entries", async () => {
    const p = open();
    for (let i = 0; i < 130; i++) console.log(`log ${i}`);
    for (let i = 0; i < 70; i++) console.error(`error ${i}`);
    p.respond(() => new Response(null, { status: 500 }));
    for (let i = 0; i < 130; i++) await fetch(`/api/r/${i}`);
    for (let i = 0; i < 15; i++) p.click(h("button", {}, `b${i}`));
    for (let i = 0; i < 35; i++) history.pushState({}, "", `/page/${i}`);
    await settle();

    const ctx = p.getContext();
    const span = <T>(list: T[], show: (item: T) => string) => [
      list.length,
      show(list[0]),
      show(list[list.length - 1]),
    ];
    expect(span(ctx.consoleLogs, (e) => e.message)).toEqual([
      100,
      "log 100",
      "error 69",
    ]);
    expect(span(ctx.consoleErrors, (e) => e.message)).toEqual([
      50,
      "error 20",
      "error 69",
    ]);
    const path = (e: NetworkEntry) => new URL(e.url).pathname;
    expect(span(ctx.networkRequests, path)).toEqual([
      100,
      "/api/r/30",
      "/api/r/129",
    ]);
    expect(span(ctx.failedRequests, path)).toEqual([
      50,
      "/api/r/80",
      "/api/r/129",
    ]);
    expect(span(ctx.clicks, (c) => c.text)).toEqual([10, "b5", "b14"]);
    expect(span(ctx.navigations, (n) => new URL(n.url).pathname)).toEqual([
      30,
      "/page/5",
      "/page/34",
    ]);
  });

  test("getContext() hands out a copy", () => {
    const p = open();
    console.log("kept");
    const first = p.getContext();
    first.consoleLogs[0].message = "changed";
    first.consoleLogs.push({ level: "log", message: "added", at: 0 });
    first.clicks.push({ selector: "x", text: "", at: 0 });
    expect(p.getContext().consoleLogs.map((e) => e.message)).toEqual(["kept"]);
    expect(p.getContext().clicks).toEqual([]);
  });
});

describe("the diagnostics feed", () => {
  test("console and network entries reach subscribers as they happen, until they unsubscribe", async () => {
    const p = open();
    const seen: DiagnosticEvent[] = [];
    const stop = subscribeDiagnostics((event) => seen.push(event));
    try {
      console.warn("low stock");
      await fetch("/api/stock");
      p.click(h("button", {}, "Buy")); // clicks are only buffered
    } finally {
      stop();
    }
    console.warn("after");
    await fetch("/api/after");

    const ctx = p.getContext();
    expect(seen).toEqual([
      { kind: "console", entry: ctx.consoleLogs[0] },
      { kind: "network", entry: ctx.networkRequests[0] },
    ]);
  });

  test("a listener that throws stops neither capture nor the listeners after it", async () => {
    const p = open();
    const seen: string[] = [];
    const stopBad = subscribeDiagnostics(() => {
      throw new Error("listener bug");
    });
    const stopGood = subscribeDiagnostics((event) => seen.push(event.kind));
    try {
      expect(() => console.error("boom")).not.toThrow();
      expect(await fetch("/api/x")).toBeInstanceOf(Response);
    } finally {
      stopBad();
      stopGood();
    }
    expect(seen).toEqual(["console", "network"]);
    expect(p.host.error).toEqual([["boom"]]);
    expect(p.getContext().consoleErrors).toHaveLength(1);
    expect(p.getContext().networkRequests).toHaveLength(1);
  });
});
