import type { ReactNode } from "react";
import { type MarkdownContext, plainText, toMarkdownBlocks } from "./markdown";
import { DOC_PAGES, docPage } from "./pages";

type Loader = () => Promise<{ default: () => ReactNode | Promise<ReactNode> }>;

/**
 * Each docs page, loaded when its Markdown is asked for. Kept here, not in `pages.ts`, because that list is read by
 * client components and must not pull every page into the browser. `docs-markdown.test.ts` fails when a page of the
 * docs navigation is missing from this table.
 */
export const PAGE_LOADERS: Record<string, Loader> = {
  "/docs": () => import("../page"),
  "/docs/quick-start": () => import("../quick-start/page"),
  "/docs/install": () => import("../install/page"),
  "/docs/configuration": () => import("../configuration/page"),
  "/docs/privacy": () => import("../privacy/page"),
  "/docs/sessions": () => import("../sessions/page"),
  "/docs/tickets": () => import("../tickets/page"),
  "/docs/integrations": () => import("../integrations/page"),
  "/docs/team": () => import("../team/page"),
  "/docs/api-keys": () => import("../api-keys/page"),
  "/docs/api-tokens": () => import("../api-tokens/page"),
  "/docs/rest-api": () => import("../rest-api/page"),
  "/docs/cli": () => import("../cli/page"),
  "/docs/mcp": () => import("../mcp/page"),
  "/docs/limits": () => import("../limits/page"),
  "/docs/data-retention": () => import("../data-retention/page"),
  "/docs/troubleshooting": () => import("../troubleshooting/page"),
  "/docs/faq": () => import("../faq/page"),
  "/docs/changelog": () => import("../changelog/page"),
};

/**
 * One docs page as Markdown, or null when there is no such page: its title, where it lives, what it is for, then the
 * page's own content. Links inside it are absolute and point at the Markdown form of other docs pages.
 */
export async function renderDoc(
  href: string,
  ctx: MarkdownContext,
  loaders: Record<string, Loader> = PAGE_LOADERS,
): Promise<string | null> {
  const load = Object.hasOwn(loaders, href) ? loaders[href] : undefined;
  if (!load) return null;
  const { title, description } = docPage(href);
  const page = await load();
  const body = await toMarkdownBlocks(await page.default(), ctx);
  return `${[
    `# ${plainText(title)}`,
    `Source: ${ctx.site}${href}`,
    `> ${plainText(description)}`,
    ...body,
  ].join("\n\n")}\n`;
}

/** Every page of the docs navigation, in reading order, each behind a `<!-- page: <path> -->` line. */
export async function renderAllDocs(
  ctx: MarkdownContext,
  loaders: Record<string, Loader> = PAGE_LOADERS,
): Promise<string> {
  const docs = await Promise.all(
    DOC_PAGES.map(async ({ href }) => {
      const doc = await renderDoc(href, ctx, loaders);
      if (doc === null) throw new Error(`No Markdown loader for ${href}`);
      return `<!-- page: ${href} -->\n${doc}`;
    }),
  );
  return docs.join("\n");
}
