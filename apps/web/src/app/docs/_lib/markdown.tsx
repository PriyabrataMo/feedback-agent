import { Fragment } from "react";
import { A, C, H3, Ol, Ul } from "../_components/prose";

/**
 * A small Markdown reader for release notes: headings, lists, paragraphs, code, bold and links. Text from GitHub
 * becomes React text nodes only, never HTML, and a link is kept only when it is http(s).
 */
const INLINE =
  /(`[^`]+`)|(\*\*[^*]+\*\*)|\[([^\]]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s)]+)/g;

const safeHref = (href: string) => (/^https?:\/\//.test(href) ? href : null);

function inline(text: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const [whole, code, bold, label, href, bare] = m;
    const key = out.length;
    if (code) out.push(<C key={key}>{code.slice(1, -1)}</C>);
    else if (bold)
      out.push(<strong key={key}>{inline(bold.slice(2, -2))}</strong>);
    else if (label && href) {
      const url = safeHref(href);
      out.push(
        url ? (
          <A key={key} href={url}>
            {inline(label)}
          </A>
        ) : (
          <Fragment key={key}>{label}</Fragment>
        ),
      );
    } else if (bare)
      out.push(
        <A key={key} href={bare}>
          {bare}
        </A>,
      );
    else out.push(whole);
    last = m.index + whole.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function Markdown({ source }: { source: string }) {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let para: string[] = [];

  const flush = () => {
    if (para.length) {
      blocks.push(<p key={blocks.length}>{inline(para.join(" "))}</p>);
      para = [];
    }
    if (list) {
      const items = list.items.map((item, i) => (
        <li key={i}>{inline(item)}</li>
      ));
      blocks.push(
        list.ordered ? (
          <Ol key={blocks.length}>{items}</Ol>
        ) : (
          <Ul key={blocks.length}>{items}</Ul>
        ),
      );
      list = null;
    }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.trimStart().startsWith("```")) {
      flush();
      const code: string[] = [];
      while (++i < lines.length && !lines[i].trimStart().startsWith("```"))
        code.push(lines[i]);
      blocks.push(
        <pre
          key={blocks.length}
          className="overflow-x-auto rounded-md bg-muted p-4 text-sm"
        >
          <code>{code.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    const heading = /^#{1,6}\s+(.*)$/.exec(line);
    const bullet = /^\s*[-*+]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (heading) {
      flush();
      blocks.push(<H3 key={blocks.length}>{inline(heading[1])}</H3>);
    } else if (bullet || numbered) {
      const ordered = !bullet;
      if (para.length || (list && list.ordered !== ordered)) flush();
      list ??= { ordered, items: [] };
      list.items.push((bullet ?? numbered)![1]);
    } else if (!line.trim()) flush();
    else if (list && /^\s+/.test(line))
      list.items[list.items.length - 1] += ` ${line.trim()}`;
    else {
      if (list) flush();
      para.push(line.trim());
    }
  }
  flush();
  return <div className="space-y-4">{blocks}</div>;
}
