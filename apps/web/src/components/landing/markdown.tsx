import Link from "next/link";

/**
 * Renders the blog's own Markdown (src/content/blog): ## and ### headings, paragraphs, - and 1. lists, > notes,
 * **bold**, `code` and [links](href). Only our files are fed to it, and it emits React nodes, never HTML.
 */
const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|\[([^\]]+)\]\(([^)\s]+)\)/g;

export const headingId = (text: string) =>
  text
    .toLowerCase()
    .replace(/[`*]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");

const LINK =
  "font-medium text-sb-ink underline decoration-sb-mark decoration-2 underline-offset-4 hover:decoration-sb-ink";

function inline(text: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const [whole, code, bold, label, href] = m;
    const key = out.length;
    if (code)
      out.push(
        <code
          key={key}
          className="rounded bg-sb-surface px-1.5 py-0.5 font-mono text-[0.85em] [overflow-wrap:anywhere]"
        >
          {code.slice(1, -1)}
        </code>,
      );
    else if (bold)
      out.push(
        <strong key={key} className="font-semibold text-sb-ink">
          {inline(bold.slice(2, -2))}
        </strong>,
      );
    else if (href.startsWith("/"))
      out.push(
        <Link key={key} href={href} className={LINK}>
          {inline(label)}
        </Link>,
      );
    else
      out.push(
        <a key={key} href={href} className={LINK}>
          {inline(label)}
        </a>,
      );
    last = m.index + whole.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** The ## headings, for an on-page contents list. */
export function outline(source: string) {
  return source
    .split("\n")
    .filter((l) => l.startsWith("## "))
    .map((l) => {
      const title = l.slice(3).trim();
      return { id: headingId(title), title };
    });
}

export function Markdown({ source }: { source: string }) {
  const blocks: React.ReactNode[] = [];
  let para: string[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let note: string[] = [];

  const flush = () => {
    const key = blocks.length;
    if (para.length) blocks.push(<p key={key}>{inline(para.join(" "))}</p>);
    else if (list) {
      const items = list.items.map((item, i) => (
        <li key={i} className="pl-1">
          {inline(item)}
        </li>
      ));
      blocks.push(
        list.ordered ? (
          <ol key={key} className="list-decimal space-y-2 pl-6">
            {items}
          </ol>
        ) : (
          <ul key={key} className="list-disc space-y-2 pl-6">
            {items}
          </ul>
        ),
      );
    } else if (note.length)
      blocks.push(
        <aside
          key={key}
          className="rounded-xl border border-sb-mark/60 bg-sb-mark/10 px-5 py-4"
        >
          <p>{inline(note.join(" "))}</p>
        </aside>,
      );
    para = [];
    list = null;
    note = [];
  };

  for (const raw of source.trim().split("\n")) {
    const line = raw.trim();
    const item = /^(-|\d+\.) (.*)$/.exec(line);
    if (!line) flush();
    else if (line.startsWith("### ")) {
      flush();
      blocks.push(
        <h3
          key={blocks.length}
          className="pt-2 font-display text-xl font-semibold text-sb-ink"
        >
          {inline(line.slice(4))}
        </h3>,
      );
    } else if (line.startsWith("## ")) {
      flush();
      const title = line.slice(3);
      blocks.push(
        <h2
          key={blocks.length}
          id={headingId(title)}
          className="scroll-mt-24 pt-6 font-display text-3xl font-bold tracking-tight text-sb-ink"
        >
          {inline(title)}
        </h2>,
      );
    } else if (line.startsWith("> ")) {
      if (!note.length) flush();
      note.push(line.slice(2));
    } else if (item) {
      const ordered = item[1] !== "-";
      if (!list || list.ordered !== ordered) {
        flush();
        list = { ordered, items: [] };
      }
      list.items.push(item[2]);
    } else if (list && raw.startsWith("  ")) {
      // A wrapped list item continues on an indented line.
      list.items[list.items.length - 1] += ` ${line}`;
    } else {
      if (list || note.length) flush();
      para.push(line);
    }
  }
  flush();

  return (
    <div className="space-y-5 text-lg leading-relaxed text-sb-soft">
      {blocks}
    </div>
  );
}

/** Rough reading time at 230 words a minute. */
export function readingMinutes(source: string) {
  return Math.max(1, Math.round(source.split(/\s+/).length / 230));
}
