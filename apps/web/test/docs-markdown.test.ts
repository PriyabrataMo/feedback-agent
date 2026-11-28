import { describe, expect, mock, test } from "bun:test";
import { createElement as h, Suspense, type ReactNode } from "react";

// The docs read the request for this environment's origins (`server-only`, `next/headers`). Outside Next that import
// throws, and the renderer is given the origins instead.
mock.module("server-only", () => ({}));

const { DOC_PAGES } = await import("../src/app/docs/_lib/pages");
const { PAGE_LOADERS, renderAllDocs, renderDoc } =
  await import("../src/app/docs/_lib/markdown-pages");
const { escapeText, toMarkdownBlocks } =
  await import("../src/app/docs/_lib/markdown");
const { Callout, ComingSoon, RefTable } =
  await import("../src/app/docs/_components/prose");
const { CodeBlock } = await import("../src/components/app/copy");

const CTX = { site: "https://site.test", api: "https://api.test" };

/** The Markdown outside code: fenced blocks and inline spans removed, which is where raw HTML would be a bug. */
function prose(markdown: string): string {
  const kept: string[] = [];
  let fence: string | null = null;
  for (const line of markdown.split("\n")) {
    const mark = /^(`{3,}|~{3,})/.exec(line)?.[1];
    if (fence === null && mark) fence = mark;
    else if (fence !== null && line.trim() === fence) fence = null;
    else if (fence === null) kept.push(line);
  }
  return kept.join("\n").replace(/(`+)[\s\S]*?\1/g, "");
}

/** Whether every opened fence is closed, the way a reader of the Markdown would pair them. */
function fencesBalanced(markdown: string): boolean {
  let fence: string | null = null;
  for (const line of markdown.split("\n")) {
    const mark = /^(`{3,}|~{3,})/.exec(line)?.[1];
    if (fence === null && mark) fence = mark;
    else if (fence !== null && line.trim() === fence) fence = null;
  }
  return fence === null;
}

describe("every page of the docs navigation is Markdown too", () => {
  test("there is a loader for each page, and for no other", () => {
    const listed = DOC_PAGES.map((p) => p.href);
    const loaded = Object.keys(PAGE_LOADERS);
    expect(
      listed.filter((href) => !loaded.includes(href)),
      "a page of app/docs/_lib/pages.ts has no line in PAGE_LOADERS (app/docs/_lib/markdown-pages.ts): add one, or agents cannot read the page",
    ).toEqual([]);
    expect(
      loaded.filter((href) => !listed.includes(href)),
      "PAGE_LOADERS names a page that is not in app/docs/_lib/pages.ts",
    ).toEqual([]);
  });

  for (const { href, title, description } of DOC_PAGES)
    test(`${href}`, async () => {
      const markdown = (await renderDoc(href, CTX)) ?? "";
      expect(
        markdown.startsWith(
          `# ${title}\n\nSource: https://site.test${href}\n\n> ${description}\n\n`,
        ),
      ).toBe(true);
      expect(markdown.length).toBeGreaterThan(400);
      expect(markdown.endsWith("\n") && !markdown.endsWith("\n\n")).toBe(true);
      expect(markdown).toMatch(/^## \S/m); // sections came through

      expect(markdown).not.toContain("[object Object]");
      expect(markdown).not.toContain("\uE000"); // a hard break that was never turned into one
      expect(fencesBalanced(markdown)).toBe(true);
      // Raw HTML outside code would show up as tags to an agent. (`<` in prose is escaped.)
      expect(prose(markdown)).not.toMatch(/(?<!\\)<\/?[A-Za-z][^>\n]*>/);
      // Every link can be followed from anywhere: absolute, and a docs page is its Markdown form.
      for (const [, url] of markdown.matchAll(/\]\(([^)]*)\)/g)) {
        expect(url).toMatch(/^(?:https?:\/\/|mailto:)/);
        if (url.startsWith("https://site.test/docs"))
          expect(url).toMatch(/\.md$/);
      }
    });

  test("the pages that need no environment render the same whatever it is", async () => {
    const other = { site: "https://other.test", api: "https://api2.test" };
    const a = (await renderDoc("/docs/faq", CTX)) ?? "";
    const b = (await renderDoc("/docs/faq", other)) ?? "";
    expect(a.replaceAll("https://site.test", "")).toBe(
      b.replaceAll("https://other.test", ""),
    );
  });
});

describe("what the pages are made of comes through as Markdown", () => {
  test("a reference table is a GitHub table", async () => {
    const markdown = (await renderDoc("/docs/rest-api", CTX)) ?? "";
    expect(markdown).toMatch(
      /\| Environment \| API \| Dashboard \|\n\| --- \| --- \| --- \|\n\| Production \| `https:\/\/api\.showbugai\.com` \|/,
    );
    // Every row of every table has as many cells as its header.
    const lines = markdown.split("\n");
    lines.forEach((line, i) => {
      if (!/^\| --- /.test(line)) return;
      const width = (row: string) => row.split(/(?<!\\)\|/).length;
      for (let j = i - 1; j <= i + 1 || /^\|/.test(lines[j] ?? ""); j++)
        if (/^\|/.test(lines[j] ?? ""))
          expect(width(lines[j])).toBe(width(line));
    });
  });

  test("code is fenced, labelled only when it is plain, and its text is kept as written", async () => {
    const markdown = (await renderDoc("/docs/cli", CTX)) ?? "";
    expect(markdown).toContain("```bash\nbunx @showbug/cli whoami\n```");
    expect(markdown).toMatch(/```json\n\{"error":\{"code":"not_found"/);
    const rest = (await renderDoc("/docs/rest-api", CTX)) ?? "";
    expect(rest).toContain("```http\nAuthorization: Bearer sbp_...\n```");
  });

  test("the exact words of a log line survive, so an agent can search for them", async () => {
    const markdown = (await renderDoc("/docs/troubleshooting", CTX)) ?? "";
    expect(markdown).toContain("[showbug] missing data-key on the script tag");
  });

  test("the overview's numbered flow and its cards are lists, without their decoration", async () => {
    const markdown = (await renderDoc("/docs", CTX)) ?? "";
    expect(markdown).toMatch(/^1\. Your page\n\n {3}loader\.js/m);
    expect(markdown).toContain(
      "- [Developers Install it in five minutes →](https://site.test/docs/quick-start.md)",
    );
    expect(markdown).not.toMatch(/^1\. 1$/m);
  });
});

describe("the install page", () => {
  test("shows this environment's origins in every snippet", async () => {
    const markdown = (await renderDoc("/docs/install", CTX)) ?? "";
    const html = `\`\`\`html
<script
  src="https://site.test/sdk/loader.js"
  data-key="pk_your_project_key"
  data-api="https://api.test"
  async
></script>
\`\`\``;
    expect(markdown).toContain(`## Plain HTML\n\n`);
    expect(markdown).toContain(html);
    expect(markdown).toMatch(
      /```tsx\n\/\/ app\/layout\.tsx\nimport Script from "next\/script";/,
    );
    expect(markdown).toMatch(
      /```tsx\n\/\/ showbug\.tsx[^\n]*\nimport \{ useEffect \} from "react";/,
    );
    expect(markdown).toContain(
      "```\nscript-src   https://site.test\nconnect-src  https://api.test\n             https://*.s3.ap-south-1.amazonaws.com\nstyle-src   'unsafe-inline'\n```",
    );
  });

  test("keeps the callouts, the lists and the links to other pages", async () => {
    const markdown = (await renderDoc("/docs/install", CTX)) ?? "";
    expect(markdown).toContain(
      "> **Use the snippet from your project page**\n>\n> The examples below",
    );
    expect(markdown).toContain(
      "- `script-src`: the loader, and `session.js`, which the loader imports",
    );
    expect(markdown).toContain(
      "Next: [Configuration](https://site.test/docs/configuration.md) lists every attribute and prop.",
    );
    // JSX is not HTML, and a plain word is not a language.
    expect(markdown).toContain(
      "```tsx\n<Showbug user={{ userId: currentUser.id, accountId: currentUser.orgId }} />\n```",
    );
  });
});

describe("llms-full.txt", () => {
  test("holds every page in reading order, each behind its marker", async () => {
    const all = await renderAllDocs(CTX);
    const markers = [...all.matchAll(/^<!-- page: (\S+) -->$/gm)].map(
      (m) => m[1],
    );
    expect(markers).toEqual(DOC_PAGES.map((p) => p.href));
    for (const { href, title } of DOC_PAGES)
      expect(all).toContain(
        `<!-- page: ${href} -->\n# ${title}\n\nSource: https://site.test${href}\n`,
      );
    expect(fencesBalanced(all)).toBe(true);
    // Splitting on the marker gives back each page exactly as its own address serves it.
    const pages = all.split(/^<!-- page: \S+ -->\n/m).slice(1);
    expect(pages.length).toBe(DOC_PAGES.length);
    expect(`${pages[2].trimEnd()}\n`).toBe(
      await renderDoc(DOC_PAGES[2].href, CTX),
    );
  });

  test("an unknown page is null, including names every object has", async () => {
    for (const href of ["/docs/nope", "/", "__proto__", "constructor", ""])
      expect(await renderDoc(href, CTX)).toBeNull();
  });
});

describe("the renderer", () => {
  const md = async (node: ReactNode) =>
    (await toMarkdownBlocks(node, CTX)).join("\n\n");

  test("headings, paragraphs, emphasis, code and links", async () => {
    expect(
      await md([
        h("h2", { key: "a" }, "Title ", h("a", { href: "#x" }, "linked")),
        h(
          "p",
          { key: "b" },
          "Use ",
          h("strong", null, "bold "),
          "and ",
          h("em", null, " slanted"),
          ", ",
          h("code", null, "a`b"),
          " or ",
          h("a", { href: "/docs/cli#top" }, "the CLI"),
          ", ",
          h("a", { href: "/dashboard" }, "the app"),
          ", ",
          h("a", { href: "https://x.test/a (b)" }, "outside"),
          ".",
        ),
      ]),
    ).toBe(
      "## Title linked\n\n" +
        "Use **bold** and *slanted*, ``a`b`` or [the CLI](https://site.test/docs/cli.md), " +
        "[the app](https://site.test/dashboard), [outside](https://x.test/a%20%28b%29).",
    );
    expect(await md(h("a", { href: "/docs" }, "Docs"))).toBe(
      "[Docs](https://site.test/docs/index.md)",
    );
  });

  test("text means itself: nothing in it becomes Markdown", async () => {
    expect(escapeText("a*b_c <x> | `y` [z](u) &amp; \\")).toBe(
      "a\\*b_c \\<x> \\| \\`y\\` [z\\](u) \\&amp; \\\\",
    );
    expect(escapeText("_lead and trail_ snake_case pk_…")).toBe(
      "\\_lead and trail_ snake_case pk_…",
    );
    expect(
      await md([
        h("p", { key: 1 }, "# not a heading"),
        h("p", { key: 2 }, "- not a list"),
        h("p", { key: 3 }, "3. not a list"),
        h("p", { key: 4 }, "> not a quote"),
        h("p", { key: 5 }, "---"),
        h("p", { key: 6 }, "<b>not html</b>"),
      ]),
    ).toBe(
      "\\# not a heading\n\n\\- not a list\n\n3\\. not a list\n\n\\> not a quote\n\n\\---\n\n\\<b>not html\\</b>",
    );
  });

  test("lists nest, and an item with several blocks keeps them together", async () => {
    expect(
      await md(
        h(
          "ul",
          null,
          h("li", null, "one"),
          h(
            "li",
            null,
            "two",
            h("ul", null, h("li", null, "inner a"), h("li", null, "inner b")),
          ),
          h(
            "li",
            null,
            h("p", null, "para"),
            h(CodeBlock, { code: "x = 1\ny = 2" }),
          ),
        ),
      ),
    ).toBe(
      "- one\n- two\n  - inner a\n  - inner b\n- para\n\n  ```\n  x = 1\n  y = 2\n  ```",
    );
    expect(
      await md(h("ol", null, h("li", null, "first"), h("li", null, "second"))),
    ).toBe("1. first\n2. second");
  });

  test("a code block is fenced with more backticks than it contains", async () => {
    expect(await md(h(CodeBlock, { code: "a ``` b\n" }))).toBe(
      "````\na ``` b\n````",
    );
    expect(await md(h(CodeBlock, { code: '{"a": [1, 2]}' }))).toBe(
      '```json\n{"a": [1, 2]}\n```',
    );
  });

  test("a table keeps its cells on one line, whatever they hold", async () => {
    expect(
      await md(
        h(RefTable, {
          head: ["Name", "Meaning"],
          rows: [
            ["a|b", h("span", null, "x ", h("code", null, "c|d"))],
            [h("ul", null, h("li", null, "one"), h("li", null, "two")), ""],
          ],
        }),
      ),
    ).toBe(
      "| Name | Meaning |\n| --- | --- |\n| a\\|b | x `c\\|d` |\n| - one - two |  |",
    );
  });

  test("a callout is a quote with its title in bold, and a badge is words", async () => {
    expect(
      await md(
        h(
          Callout,
          { title: "Careful" },
          h("p", null, "Read this", h(ComingSoon)),
        ),
      ),
    ).toBe("> **Careful**\n>\n> Read this (coming soon)");
  });

  test("decoration is dropped, and Suspense, fragments and async components are looked through", async () => {
    const Later = async () => h("p", null, "later");
    expect(
      await md(
        h(
          Suspense,
          { fallback: "Loading…" },
          h("span", { "aria-hidden": "true" }, "★"),
          h("div", null, h(Later)),
          h("hr"),
        ),
      ),
    ).toBe("later\n\n---");
  });

  test("a hard break is a break, in a paragraph and nowhere else", async () => {
    expect(await md(h("p", null, "one", h("br"), "two"))).toBe("one  \ntwo");
    expect(await md(h("h3", null, "one", h("br"), "two"))).toBe("### one two");
  });

  test("a client component, or anything it cannot render, fails loudly", async () => {
    const client = Object.defineProperty(function Pretty() {}, "$$typeof", {
      value: Symbol.for("react.client.reference"),
    });
    await expect(md(h(client as never))).rejects.toThrow(
      /Cannot render <Pretty> to Markdown/,
    );
    await expect(md(Promise.resolve("x") as never)).rejects.toThrow(
      /Cannot render a object/,
    );
  });
});
