/**
 * A docs page as Markdown, made from the page itself: the same React tree the HTML comes from, so there is one copy
 * of the content and the two cannot drift. Agents read this form (`/docs/<page>.md`, `Accept: text/markdown`,
 * `/llms-full.txt`).
 *
 * Two steps. `toTree` walks the React tree and resolves it into plain elements: it calls server components (sync or
 * async), looks through `Suspense`, and recognises the few components it cannot call or should not show (the page
 * chrome, the client-side code block and link, the reference table, the environment-specific snippets). `blocks` then
 * turns that tree into GitHub-flavoured Markdown. A component or element it does not know is an error, not silent
 * garbage, so a new kind of content cannot slip into the docs unread.
 */
import Link from "next/link";
import {
  Fragment,
  Suspense,
  isValidElement,
  type ReactElement,
  type ReactNode,
} from "react";
import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { Callout, ComingSoon, RefTable } from "../_components/prose";
import { Snippet, snippetCode, type SnippetKind } from "../_components/snippet";

/** What differs between environments: the web origin (where `.md` links and the loader live) and the API's. */
export type MarkdownContext = { site: string; api: string };

type Props = { children?: ReactNode } & Record<string, unknown>;
type El = { tag: string; props: Record<string, unknown>; kids: Tree[] };
type Tree = string | El;

const make = (
  tag: string,
  kids: Tree[] = [],
  props: Record<string, unknown> = {},
): El => ({ tag, props, kids });

// --- step 1: React tree to plain elements ------------------------------------------------------------

const nameOf = (type: unknown) =>
  String((type as { displayName?: string; name?: string })?.name || type);

// What React marks a client component with when the server imports it (it cannot be called, only rendered by a browser).
const CLIENT_REFERENCE = Symbol.for("react.client.reference");

async function toTree(node: ReactNode, ctx: MarkdownContext): Promise<Tree[]> {
  if (node === null || node === undefined || typeof node === "boolean")
    return [];
  if (typeof node === "string") return [node];
  if (typeof node === "number" || typeof node === "bigint")
    return [String(node)];
  if (Array.isArray(node))
    return (await Promise.all(node.map((n) => toTree(n, ctx)))).flat();
  if (!isValidElement(node))
    throw new Error(`Cannot render a ${typeof node} to Markdown`);

  const { props } = node as ReactElement<Props>;
  const type: unknown = node.type;
  const kids = () => toTree(props.children, ctx);

  // Page chrome and wrappers: only what is inside matters.
  if (type === Fragment || type === Suspense || type === DocPage) return kids();
  if (type === ComingSoon) return [" (coming soon)"]; // the badge's own margin is the space before it
  if (type === Link) return [make("a", await kids(), { href: props.href })];
  if (type === CodeBlock) return [make("pre", [String(props.code)])];
  if (type === Snippet) {
    const kind = props.kind as SnippetKind;
    const lang = kind === "csp" ? "" : kind === "html" ? "html" : "tsx";
    return [make("pre", [snippetCode(kind, ctx.site, ctx.api)], { lang })];
  }
  if (type === Callout)
    return [
      make("blockquote", [
        make("p", [
          make("strong", await toTree(props.title as ReactNode, ctx)),
        ]),
        ...(await kids()),
      ]),
    ];
  if (type === RefTable) {
    const { head, rows } = props as unknown as {
      head: string[];
      rows: ReactNode[][];
    };
    const row = async (tag: string, cells: ReactNode[]) =>
      make(
        "tr",
        await Promise.all(
          cells.map(async (cell) => make(tag, await toTree(cell, ctx))),
        ),
      );
    return [
      make("table", [
        await row("th", head),
        ...(await Promise.all(rows.map((cells) => row("td", cells)))),
      ]),
    ];
  }

  if (typeof type === "string") {
    // Decoration for the eye (a connecting line, a number badge the list already carries).
    if (props["aria-hidden"] === true || props["aria-hidden"] === "true")
      return [];
    return [make(type, await kids(), props)];
  }
  // In the server runtime a client component is a function too, one that throws when called: say what it is instead.
  const client = (type as { $$typeof?: symbol } | null)?.$$typeof;
  if (typeof type === "function" && client !== CLIENT_REFERENCE) {
    const component = type as (props: Props) => ReactNode | Promise<ReactNode>;
    return toTree(await component(props), ctx);
  }
  throw new Error(
    `Cannot render <${nameOf(type)}> to Markdown: it is a client component or an unknown kind of element. ` +
      "Teach app/docs/_lib/markdown.ts about it.",
  );
}

// --- step 2: plain elements to Markdown ---------------------------------------------------------------

const HEADING = /^h([1-6])$/;
// Elements that stand on their own line(s). Anything else is inline: text, links, code, emphasis, spans.
const BLOCK = new Set([
  "p",
  "ul",
  "ol",
  "li",
  "pre",
  "table",
  "thead",
  "tbody",
  "tfoot",
  "tr",
  "blockquote",
  "hr",
  "div",
  "section",
  "article",
  "header",
  "footer",
  "main",
  "nav",
  "aside",
  "figure",
  "figcaption",
  "details",
  "summary",
  "dl",
  "dt",
  "dd",
  "form",
  "fieldset",
]);
const LIST_ITEM = /^(?:[-+*]|\d+[.)]) /;
const BREAK = "\uE000"; // a hard line break, until the paragraph is tidied

const isBlockTag = (tag: string) => BLOCK.has(tag) || HEADING.test(tag);

const text = (nodes: Tree[]): string =>
  nodes.map((n) => (typeof n === "string" ? n : text(n.kids))).join("");

/** One line: breaks and runs of whitespace become single spaces. For headings, table cells and link text. */
const collapse = (s: string) =>
  s.replaceAll(BREAK, " ").replace(/\s+/g, " ").trim();

/**
 * Text that means itself: nothing in it may be read as Markdown. Only what could change the meaning is escaped, so
 * an agent can still search the page for the exact words (a log line like `[showbug] missing data-key`): brackets
 * are left alone unless they would make a link, and an underscore only when it could open emphasis.
 */
export const escapeText = (s: string) =>
  s
    .replace(/\\/g, "\\\\")
    .replace(/[`*<|]/g, "\\$&")
    .replace(/\]\(/g, "\\](")
    .replace(/&(?=#?\w+;)/g, "\\&")
    .replace(/(?<![A-Za-z0-9])_/g, "\\_");

/** A line that would start a heading, list, quote, rule or fence is escaped, so a paragraph stays a paragraph. */
function plainLine(line: string): string {
  const digits = /^(\d+)([.)])(\s)/.exec(line);
  if (digits) return line.replace(/^(\d+)([.)])/, "$1\\$2");
  return /^(?:#{1,6}(?:\s|$)|>|[-+](?:\s|$)|[-_=]{3,}\s*$|`{3,}|~{3,})/.test(
    line,
  )
    ? `\\${line}`
    : line;
}

function paragraph(raw: string): string {
  return raw
    .split(BREAK)
    .map(collapse)
    .filter(Boolean)
    .map(plainLine)
    .join("  \n");
}

function codeSpan(s: string): string {
  const code = collapse(s);
  if (!code) return "";
  const longest = Math.max(
    0,
    ...[...code.matchAll(/`+/g)].map((m) => m[0].length),
  );
  const ticks = "`".repeat(longest + 1);
  const pad = code.startsWith("`") || code.endsWith("`") ? " " : "";
  return `${ticks}${pad}${code}${pad}${ticks}`;
}

/** `**text**` without the spaces that would stop it being emphasis. */
function emphasis(mark: string, inner: string): string {
  const body = inner.trim();
  if (!body) return inner;
  const lead = inner.slice(0, inner.length - inner.trimStart().length);
  const trail = inner.slice(inner.trimEnd().length);
  return `${lead}${mark}${body}${mark}${trail}`;
}

/** Where a link goes in the Markdown: docs pages become their `.md` form, other paths are made absolute. */
function href(raw: unknown, ctx: MarkdownContext): string | null {
  if (typeof raw !== "string" || !raw || raw.startsWith("#")) return null;
  let url = raw;
  if (raw.startsWith("/") && !raw.startsWith("//")) {
    const path = raw.split(/[?#]/, 1)[0].replace(/(.)\/$/, "$1");
    url =
      path === "/docs"
        ? `${ctx.site}/docs/index.md`
        : path.startsWith("/docs/")
          ? `${ctx.site}${path}.md`
          : `${ctx.site}${raw}`;
  }
  return url.replace(/ /g, "%20").replace(/\(/g, "%28").replace(/\)/g, "%29");
}

function inline(nodes: Tree[], ctx: MarkdownContext): string {
  return nodes
    .map((node) => {
      if (typeof node === "string") return escapeText(node);
      switch (node.tag) {
        case "a": {
          const label = collapse(inline(node.kids, ctx));
          const url = href(node.props.href, ctx);
          return url === null ? label : `[${label || url}](${url})`;
        }
        case "code":
        case "kbd":
        case "samp":
          return codeSpan(text(node.kids));
        case "strong":
        case "b":
          return emphasis("**", inline(node.kids, ctx));
        case "em":
        case "i":
          return emphasis("*", inline(node.kids, ctx));
        case "br":
          return BREAK;
        default:
          // A block where only inline content fits (a list in a table cell): it keeps its words, on one line.
          return isBlockTag(node.tag)
            ? blocks([node], ctx).join(" ")
            : inline(node.kids, ctx);
      }
    })
    .join("");
}

/** Which language a code block is, when it is plain enough to be sure. A wrong label is worse than none. */
function languageOf(code: string): string {
  const first = code.trimStart();
  if (/^[{[][\s\S]*[}\]]\s*$/.test(first)) return "json";
  // Markup starts with a lowercase tag or a comment; a capitalised tag (`<Showbug />`) is JSX.
  if (/^<(?:!--|[a-z][a-z0-9-]*[\s>])/.test(first) || /^<!doctype/i.test(first))
    return "html";
  if (/^(?:\/\/ .*\n)?\s*import\s.+from\s["']/.test(first)) return "tsx";
  if (/^<[A-Z][\w.]*[\s/>]/.test(first)) return "tsx";
  if (/^import [\w.]+(?:, [\w.]+)*\s*$/m.test(first)) return "python";
  if (/^window\./.test(first)) return "js";
  if (/^\s*(?:jobs|runs-on|steps):/m.test(first)) return "yaml";
  if (/^(?:[A-Z][A-Za-z-]*: \S|HTTP\/\d)/.test(first)) return "http";
  if (
    /^(?:\$ |curl |showbug |bunx |npx |npm |bun |claude |export [A-Z_][A-Z0-9_]*=|printf |jq |git |docker |echo |cd |brew )/m.test(
      first,
    )
  )
    return "bash";
  return "";
}

function fence(el: El): string {
  const code = text(el.kids).replace(/\r\n?/g, "\n").replace(/\n+$/, "");
  const labelled = typeof el.props.lang === "string" ? el.props.lang : null;
  const lang = labelled ?? languageOf(code);
  const longest = Math.max(
    0,
    ...[...code.matchAll(/`+/g)].map((m) => m[0].length),
  );
  const ticks = "`".repeat(Math.max(3, longest + 1));
  return `${ticks}${lang}\n${code}\n${ticks}`;
}

const indent = (block: string, pad: string) =>
  block
    .split("\n")
    .map((line) => (line ? pad + line : line))
    .join("\n");

function list(el: El, ctx: MarkdownContext): string {
  const items = el.kids.filter(
    (k): k is El => typeof k !== "string" && k.tag === "li",
  );
  return items
    .map((item, i) => {
      const marker = el.tag === "ol" ? `${i + 1}.` : "-";
      const [first, ...more] = blocks(item.kids, ctx);
      if (first === undefined) return marker;
      const pad = " ".repeat(marker.length + 1);
      return more.reduce(
        // A nested list hugs its item; anything else after the first block is a paragraph of its own.
        (all, b) =>
          `${all}${LIST_ITEM.test(b) ? "\n" : "\n\n"}${indent(b, pad)}`,
        `${marker} ${indent(first, pad).slice(pad.length)}`,
      );
    })
    .join("\n");
}

function table(el: El, ctx: MarkdownContext): string {
  const rows: El[] = [];
  const collect = (nodes: Tree[]) => {
    for (const n of nodes) {
      if (typeof n === "string") continue;
      if (n.tag === "tr") rows.push(n);
      else collect(n.kids);
    }
  };
  collect(el.kids);
  const cells = rows.map((row) =>
    row.kids
      .filter((c): c is El => typeof c !== "string" && /^t[dh]$/.test(c.tag))
      // A raw pipe is left only in code or a link, which a table cell must still escape.
      .map((c) => collapse(inline(c.kids, ctx)).replace(/(?<!\\)\|/g, "\\|")),
  );
  const width = Math.max(0, ...cells.map((r) => r.length));
  if (!width) return "";
  const line = (r: string[]) =>
    `| ${[...r, ...Array<string>(width - r.length).fill("")].join(" | ")} |`;
  const [head, ...body] = cells;
  return [
    line(head),
    line(Array<string>(width).fill("---")),
    ...body.map(line),
  ].join("\n");
}

function block(el: El, ctx: MarkdownContext): string[] {
  const level = HEADING.exec(el.tag)?.[1];
  if (level) {
    const title = collapse(inline(el.kids, ctx));
    return title ? [`${"#".repeat(Number(level))} ${title}`] : [];
  }
  switch (el.tag) {
    case "ul":
    case "ol":
      return [list(el, ctx)].filter(Boolean);
    case "pre":
      return [fence(el)];
    case "table":
      return [table(el, ctx)].filter(Boolean);
    case "hr":
      return ["---"];
    case "blockquote": {
      const inner = blocks(el.kids, ctx);
      return inner.length
        ? [
            inner
              .join("\n\n")
              .split("\n")
              .map((line) => (line ? `> ${line}` : ">"))
              .join("\n"),
          ]
        : [];
    }
    default:
      return blocks(el.kids, ctx); // a container: its blocks, and its loose text as paragraphs
  }
}

/** The Markdown blocks of some nodes: runs of inline content become paragraphs, block elements stand alone. */
function blocks(nodes: Tree[], ctx: MarkdownContext): string[] {
  const out: string[] = [];
  let run: Tree[] = [];
  const flush = () => {
    const para = paragraph(inline(run, ctx));
    if (para) out.push(para);
    run = [];
  };
  for (const node of nodes) {
    if (typeof node !== "string" && isBlockTag(node.tag)) {
      flush();
      out.push(...block(node, ctx));
    } else run.push(node);
  }
  flush();
  return out;
}

/** The Markdown blocks of a React node (a page's body, or any piece of it). */
export async function toMarkdownBlocks(
  node: ReactNode,
  ctx: MarkdownContext,
): Promise<string[]> {
  return blocks(await toTree(node, ctx), ctx);
}

/** One line of plain text, safe to put after `# ` or `> `. */
export const plainText = (s: string) => collapse(escapeText(s));
