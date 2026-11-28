import { describe, expect, test } from "bun:test";
import { markdownSlug, prefersMarkdown } from "../src/lib/accept";

// What real clients send.
const BROWSER =
  "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8";
const CURL = "*/*";

describe("prefersMarkdown", () => {
  test("a client that names markdown, and not html, gets it", () => {
    expect(prefersMarkdown("text/markdown")).toBe(true);
    expect(prefersMarkdown("text/markdown, */*;q=0.1")).toBe(true);
    expect(prefersMarkdown("text/x-markdown")).toBe(true);
    expect(prefersMarkdown("TEXT/Markdown")).toBe(true);
  });

  test("markdown must be at least as preferred as html", () => {
    expect(prefersMarkdown("text/markdown, text/html;q=0.9")).toBe(true);
    expect(prefersMarkdown("text/markdown, text/html")).toBe(true); // a tie is markdown: it was asked for by name
    expect(prefersMarkdown("text/html, text/markdown;q=0.9")).toBe(false);
    expect(prefersMarkdown("text/markdown;q=0.5, text/html;q=0.8")).toBe(false);
    expect(prefersMarkdown("text/html;q=0.1, text/markdown;q=0.2")).toBe(true);
  });

  test("a browser, curl and a missing header keep getting html", () => {
    expect(prefersMarkdown(BROWSER)).toBe(false);
    expect(prefersMarkdown(CURL)).toBe(false);
    expect(prefersMarkdown("text/*")).toBe(false);
    expect(prefersMarkdown("text/plain")).toBe(false);
    expect(prefersMarkdown("")).toBe(false);
    expect(prefersMarkdown(null)).toBe(false);
  });

  test("q=0 refuses markdown, and a broken q does not make it a stranger", () => {
    expect(prefersMarkdown("text/markdown;q=0")).toBe(false);
    expect(prefersMarkdown("text/markdown;q=0.0, text/html")).toBe(false);
    expect(prefersMarkdown("text/markdown;q=abc")).toBe(true);
    expect(prefersMarkdown("text/markdown;q=7")).toBe(true); // clamped to 1
    expect(prefersMarkdown("text/markdown ; q=0.5 , text/html ; q=0.5")).toBe(
      true,
    );
  });
});

describe("markdownSlug", () => {
  test("a .md address always asks for markdown, whatever the browser says", () => {
    expect(markdownSlug("/docs/install.md", BROWSER)).toBe("install");
    expect(markdownSlug("/docs/rest-api.md", null)).toBe("rest-api");
    expect(markdownSlug("/docs/index.md", CURL)).toBe("index");
    expect(markdownSlug("/docs/install.md/", null)).toBe("install");
  });

  test("a docs page asks for it only through Accept", () => {
    expect(markdownSlug("/docs/install", "text/markdown")).toBe("install");
    expect(markdownSlug("/docs", "text/markdown, text/html;q=0.9")).toBe(
      "index",
    );
    expect(markdownSlug("/docs/", "text/markdown")).toBe("index");
    expect(markdownSlug("/docs/install", BROWSER)).toBeNull();
    expect(markdownSlug("/docs", CURL)).toBeNull();
    expect(markdownSlug("/docs/install/", null)).toBeNull();
  });

  test("anything else is left alone", () => {
    for (const path of [
      "/",
      "/dashboard",
      "/docs.md",
      "/docs/a/b",
      "/docs/a/b.md",
      "/docs/.md",
      "/docs/Install.md",
      "/docs/install.html",
      "/docs/in stall.md",
      "/docsx",
      "/docs-md/install",
      "/llms.txt",
    ])
      expect(markdownSlug(path, "text/markdown")).toBeNull();
  });
});
