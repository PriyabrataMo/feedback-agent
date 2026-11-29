import { afterEach, describe, expect, test } from "bun:test";
import { ownRequests } from "../src/own-requests";
import { type Page, openPage } from "./fake-page";

const PAGE = "https://shop.example/checkout?step=2";
const SESSIONS = "https://api.showbug.example/api/v1/sessions";

let page: Page | undefined;
afterEach(() => {
  page?.close();
  page = undefined;
});

describe("ownRequests", () => {
  test("the API's /api/v1 addresses are the SDK's own, and nothing else is", () => {
    const { isOwn } = ownRequests("https://api.showbug.example", PAGE);
    expect(isOwn(SESSIONS)).toBe(true);
    expect(isOwn(`${SESSIONS}/ses_1/end?attempt=2`)).toBe(true);
    expect(isOwn("https://api.showbug.example/health")).toBe(false);
    expect(isOwn("https://shop.example/api/v1/sessions")).toBe(false);
    expect(
      isOwn("https://api.showbug.example.evil.example/api/v1/sessions"),
    ).toBe(false);
    expect(isOwn("http://api.showbug.example/api/v1/sessions")).toBe(false);
  });

  test("data-api names the API however it is written", () => {
    // What the loader passes on: the attribute as written, without one trailing slash.
    for (const apiBase of [
      "https://API.Showbug.example",
      "HTTPS://api.showbug.example",
      "https://api.showbug.example:443",
      "https://api.showbug.example/",
    ])
      expect(ownRequests(apiBase, PAGE).isOwn(SESSIONS)).toBe(true);
    // Behind a path, and relative to the page.
    expect(
      ownRequests("https://Shop.example:443/showbug", PAGE).isOwn(
        "https://shop.example/showbug/api/v1/sessions",
      ),
    ).toBe(true);
    expect(
      ownRequests("/showbug", PAGE).isOwn(
        "https://shop.example/showbug/api/v1/sessions",
      ),
    ).toBe(true);
    expect(
      ownRequests("/showbug", PAGE).isOwn(
        "https://shop.example/api/v1/sessions",
      ),
    ).toBe(false);
  });

  test("an address the session marks is its own, whatever its query", () => {
    const own = ownRequests("https://api.showbug.example", PAGE);
    own.markOwn(
      "https://bucket.s3.example/ses_1/chunk-1.webm?X-Amz-Signature=a",
    );
    expect(
      own.isOwn(
        "https://bucket.s3.example/ses_1/chunk-1.webm?X-Amz-Signature=b",
      ),
    ).toBe(true);
    expect(own.isOwn("https://bucket.s3.example/ses_1/chunk-1.webm")).toBe(
      true,
    );
    expect(own.isOwn("https://bucket.s3.example/ses_1/chunk-2.webm")).toBe(
      false,
    );
    expect(own.isOwn("https://bucket.s3.example/ses_1")).toBe(false);
  });

  test("a marked address matches the one the browser requests", () => {
    const own = ownRequests("https://api.showbug.example", PAGE);
    own.markOwn(
      "https://Bucket.S3.example:443/ses_1/chunk 1.webm?X-Amz-Signature=a",
    );
    expect(
      own.isOwn(
        "https://bucket.s3.example/ses_1/chunk%201.webm?X-Amz-Signature=a",
      ),
    ).toBe(true);
  });

  test("a data-api that is not an address does not break the page", () => {
    const own = ownRequests("http://[", PAGE);
    expect(own.isOwn(SESSIONS)).toBe(false);
    expect(() => own.markOwn("http://[")).not.toThrow();
  });
});

describe("the SDK's traffic in the page's diagnostics", () => {
  test("stays out of them when data-api is not written as the browser writes it", async () => {
    // What the loader does: data-api as written, its requests built from it, uploads marked as they start.
    const apiBase = "https://API.Showbug.example:443";
    const own = ownRequests(apiBase, PAGE);
    page = openPage({ href: PAGE, own: own.isOwn });

    await fetch(`${apiBase}/api/v1/sessions`, { method: "POST" });
    const upload = `${apiBase}/api/v1/storage/ses_1/chunk-1.webm?sig=abc`;
    own.markOwn(upload);
    await fetch(upload, { method: "PUT" });
    await fetch("https://shop.example/api/cart");

    expect(page.getContext().networkRequests.map((e) => e.url)).toEqual([
      "https://shop.example/api/cart",
    ]);
  });
});
