import { afterEach, expect, mock, test } from "bun:test";
import * as nextServer from "next/server";
import { random, reset, setEnv } from "./server-kit";
import { DOC_PAGES, DOC_SECTIONS } from "../src/app/docs/_lib/pages";
import robots from "../src/app/robots";
import sitemap from "../src/app/sitemap";
import { POSTS } from "../src/content/blog";
import { COMPARISONS } from "../src/content/compare";
import { USE_CASES } from "../src/content/use-cases";
import {
  CANONICAL_URL as SITE_URL,
  SITE_DESCRIPTION,
  SITE_TITLE,
  SITE_UPDATED,
  siteUrl,
} from "../src/lib/site";
import { snippets } from "../src/lib/snippets";

// connection() needs a request to wait for, and there is none here.
const realServer = { ...nextServer };
mock.module("next/server", () => ({
  ...realServer,
  connection: async () => {},
}));
const llms = await import("../src/app/llms.txt/route");

afterEach(reset);

const tsx = new Bun.Transpiler({ loader: "tsx" });

/** The script tags of an HTML snippet, as a parser reads them. */
async function scriptTags(html: string) {
  const tags: Record<string, string>[] = [];
  await new HTMLRewriter()
    .on("script", {
      element: (el) => void tags.push(Object.fromEntries(el.attributes)),
    })
    .transform(new Response(html))
    .text();
  return tags;
}

/** Runs the React snippet's component, effects at once, and returns the script it adds to the page. */
function reactLoads(code: string) {
  const body = tsx
    .transformSync(code)
    .replace(/^import .*$/m, "")
    .replace(/^export /m, "");
  const added: {
    src?: string;
    async?: boolean;
    dataset: Record<string, string>;
  }[] = [];
  const document = {
    querySelector: () => null,
    createElement: () => ({ dataset: {} }),
    body: { appendChild: (el: (typeof added)[number]) => void added.push(el) },
  };
  const Showbug = new Function(
    "useEffect",
    "document",
    "window",
    `${body}; return Showbug;`,
  )((effect: () => void) => effect(), document, {});
  Showbug({});
  return added;
}

test("the install code carries the key and this environment's origins, as HTML, Next and React", async () => {
  const loader = "https://app.example/sdk/loader.js";
  const api = "https://api.example";
  const key = "pk_AbCd1234";
  const code = snippets(loader, api, key);
  expect(await scriptTags(code.html)).toEqual([
    { src: loader, "data-key": key, "data-api": api, async: "" },
  ]);
  expect(() => tsx.transformSync(code.next)).not.toThrow();
  expect(code.next).toContain(
    `src="${loader}"\n          data-key="${key}"\n          data-api="${api}"`,
  );
  expect(reactLoads(code.react)).toEqual([
    { src: loader, async: true, dataset: { showbug: "", key, api } },
  ]);
});

test("any key the API issues and any origin give working install code with exactly those values", async () => {
  const r = random(6);
  const CHARS =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-";
  const word = (n: number) =>
    Array.from({ length: n }, () => CHARS[r.int(36) + 26]).join("");
  for (let i = 0; i < 300; i++) {
    // The API's shape for a public key: ^pk_[A-Za-z0-9_-]{6,64}$
    const key = `pk_${Array.from({ length: 6 + r.int(59) }, () => r.pick([...CHARS])).join("")}`;
    const host = `${word(1 + r.int(8))}.${r.pick(["example", "test", "localhost"])}`;
    const port = r.int(2) ? `:${1000 + r.int(9000)}` : "";
    const site = `${r.pick(["http", "https"])}://${host}${port}`;
    const loader = `${site}/sdk/loader.js`;
    const api = r.int(2) ? site : `https://api.${host}`;
    const code = snippets(loader, api, key);
    expect(await scriptTags(code.html)).toEqual([
      { src: loader, "data-key": key, "data-api": api, async: "" },
    ]);
    expect(() => tsx.transformSync(code.next), key).not.toThrow();
    expect(reactLoads(code.react)[0]).toEqual({
      src: loader,
      async: true,
      dataset: { showbug: "", key, api },
    });
  }
});

test("search engines are kept out of the app and given every public page once", async () => {
  setEnv({ SITE_URL: "https://showbugai.com" });
  const { rules, sitemap: map } = (await robots()) as {
    rules: { userAgent: string; allow: string; disallow: string[] };
    sitemap?: string;
  };
  expect(rules.userAgent).toBe("*");
  expect(rules.disallow).toEqual(
    expect.arrayContaining(["/dashboard", "/demo", "/api/"]),
  );
  expect(map).toBe(`${SITE_URL}/sitemap.xml`);
  const urls = sitemap().map((entry) => entry.url);
  expect(urls[0]).toBe(SITE_URL);
  expect(new Set(urls).size).toBe(urls.length);
  expect(urls.toSorted()).toEqual(
    [
      SITE_URL,
      ...DOC_PAGES.map(({ href }) => `${SITE_URL}${href}`),
      ...USE_CASES.map(({ slug }) => `${SITE_URL}/for/${slug}`),
      `${SITE_URL}/blog`,
      ...POSTS.map(({ slug }) => `${SITE_URL}/blog/${slug}`),
      `${SITE_URL}/compare`,
      ...COMPARISONS.map(({ slug }) => `${SITE_URL}/compare/${slug}`),
    ].toSorted(),
  );
  for (const url of urls) {
    const { origin, pathname } = new URL(url);
    expect(origin).toBe(new URL(SITE_URL).origin);
    expect(pathname).not.toContain("//");
    expect(rules.disallow.some((path) => pathname.startsWith(path))).toBe(
      false,
    );
  }
  for (const { lastModified } of sitemap())
    expect(Number.isNaN(new Date(lastModified!).getTime())).toBe(false);
});

test("robots.txt lists no sitemap on a host that is not the canonical one", async () => {
  setEnv({ SITE_URL: "https://preprod.showbugai.com" });
  expect((await robots()).sitemap).toBeUndefined();
});

test("the site's own address is read at run time, with a default per mode", () => {
  setEnv({ SITE_URL: " https://dev.showbugai.com// " });
  expect(siteUrl()).toBe("https://dev.showbugai.com");
  setEnv({ SITE_URL: undefined, NODE_ENV: "production" });
  expect(siteUrl()).toBe("https://showbugai.com");
  setEnv({ NODE_ENV: "development" });
  expect(siteUrl()).toBe("http://localhost:3000");
});

test("the site's title and description fit a search result, and its date is a real day", () => {
  expect(SITE_URL).toMatch(/^https?:\/\/[^/]+$/);
  expect(SITE_TITLE.length).toBeLessThanOrEqual(60);
  expect(SITE_DESCRIPTION.length).toBeLessThanOrEqual(160);
  expect(SITE_UPDATED).toMatch(/^\d{4}-\d\d-\d\d$/);
  expect(new Date(SITE_UPDATED).toISOString().slice(0, 10)).toBe(SITE_UPDATED);
});

test("/llms.txt lists every docs page on this site and the API this environment uses", async () => {
  setEnv({
    APP_URL: "https://app.example/",
    PUBLIC_API_URL: "https://api.example/",
  });
  const res = await llms.GET();
  expect(res.headers.get("content-type")).toBe("text/plain; charset=utf-8");
  expect(res.headers.get("cache-control")).toBe("public, max-age=300");
  const text = await res.text();
  expect(text).toStartWith("# Showbug\n");
  expect(text).toEndWith("\n");
  expect(text).not.toEndWith("\n\n");
  for (const { title } of DOC_SECTIONS)
    expect(text).toContain(`\n## ${title}\n`);
  for (const { title, href, description } of DOC_PAGES)
    expect(text).toContain(
      `- [${title}](https://app.example${href}): ${description}`,
    );
  expect(text).toContain("(https://api.example/api/v1/openapi.json)");
  expect(text).toContain("(https://api.example/mcp)");
  for (const [, link] of text.matchAll(/\]\(([^)]+)\)/g))
    expect(["https://app.example", "https://api.example"]).toContain(
      new URL(link!).origin,
    );
});

test("/llms.txt without an API address: production's in production, the local one in development", async () => {
  setEnv({
    APP_URL: "https://app.example",
    PUBLIC_API_URL: undefined,
    NODE_ENV: "production",
  });
  expect(await (await llms.GET()).text()).toContain(
    "(https://api.showbugai.com/mcp)",
  );
  setEnv({ NODE_ENV: "development" });
  expect(await (await llms.GET()).text()).toContain(
    "(http://localhost:8000/mcp)",
  );
});
