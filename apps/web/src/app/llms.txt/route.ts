import { connection } from "next/server";
import { apiOrigin } from "@/app/docs/_lib/markdown-context";
import { DOC_SECTIONS } from "@/app/docs/_lib/pages";
import { publicOrigin } from "@/lib/server/data";

/** A docs page's address in its Markdown form (the overview is `index.md`). */
const markdownUrl = (site: string, href: string) =>
  `${site}${href === "/docs" ? "/docs/index" : href}.md`;

/**
 * /llms.txt (llmstxt.org): a Markdown index of Showbug for AI agents. It is built per request, so each
 * environment links to its own origins, and from DOC_SECTIONS, so a new docs page is listed without
 * editing this file. (`dynamic` is not allowed with Cache Components; reading the request does it.)
 */
export async function GET() {
  await connection();
  const site = await publicOrigin();
  const api = apiOrigin();

  const docs = DOC_SECTIONS.flatMap(({ title, pages }) => [
    `## ${title}`,
    "",
    ...pages.map(
      ({ title: name, href, description }) =>
        `- [${name}](${markdownUrl(site, href)}): ${description}`,
    ),
    "",
  ]);

  const body = [
    "# Showbug",
    "",
    "> Showbug adds a “Report a problem” button to a web app. A user shares their browser tab and describes the problem to a voice agent. The team gets the screen recording, a replay of the page, console and network activity, a transcript and a written summary, and a ticket in Linear, GitHub or a webhook. A REST API, a CLI and an MCP server let customers and AI agents manage a whole organisation: projects, SDK keys, allowed origins, members, integrations, deliveries and recorded sessions.",
    "",
    "For agents:",
    "",
    `- Read these docs as Markdown: add \`.md\` to a docs page's address (\`${site}/docs/install.md\`; the overview is \`${site}/docs/index.md\`), or send \`Accept: text/markdown\` to the page's own address. [llms-full.txt](${site}/llms-full.txt) is every page in one file. Over MCP, \`search_docs\` and \`get_doc\` do the same.`,
    "- Set a site up in one command: `npx @showbug/cli init` signs in through the browser (a person approves a short code), creates or picks a project, allows its origins, adds the install snippet to the app and prints the diff. `npx @showbug/cli doctor <project> --url <page>` checks that the widget is installed and allowed. `npx @showbug/cli snippet <project>` prints the install code alone.",
    "- Without the CLI: `GET /api/v1/orgs/{org_id}/projects/{project_id}/install` (MCP `get_install_snippet`) returns the exact script tag, loader URL, API URL and key for html, Next.js (`next-app`) or React, and `POST /api/v1/orgs/{org_id}/projects/{project_id}/verify` (MCP `verify_install`) checks a page and says what to fix.",
    "- Authenticate with an API token: send `Authorization: Bearer sbp_...`. An owner or admin creates one in the dashboard under Settings, API tokens, or `showbug login` makes a read-only one through the browser. It belongs to one organisation, acts for its creator (never above admin) and is limited to its scopes.",
    "- The OpenAPI 3.1 document is the source of truth for the API: every operation, its id, the scope it needs, and its schemas. Operation ids are also the MCP tool names in snake_case (`listProjects` is `list_projects`).",
    "- Rate limit: 120 requests per minute per token. Read the `RateLimit-Remaining` header, and wait `Retry-After` seconds after a 429.",
    '- Errors are `{"error": {"code": "...", "message": "..."}}`, with `field`, `allowed` and `requiredScope` when they help you correct the request: branch on `code`. Lists take `limit` and `cursor` and answer `nextCursor`. Send an `Idempotency-Key` header on creates so a retry cannot make a duplicate.',
    "",
    "## API, MCP and CLI",
    "",
    `- [OpenAPI document](${api}/api/v1/openapi.json): OpenAPI 3.1 description of every endpoint, with operation ids, required scopes, examples and error responses. Public, no token needed.`,
    `- [MCP endpoint](${api}/mcp): Model Context Protocol server over streamable HTTP (POST only), authenticated with the same Bearer token. Tools are named after the operation ids; \`search_docs\` and \`get_doc\` read these docs.`,
    `- [CLI](${markdownUrl(site, "/docs/cli")}): Run \`npx @showbug/cli\` (command \`showbug\`). It reads \`SHOWBUG_TOKEN\` and prints JSON with \`--json\`.`,
    `- [All the docs in one file](${site}/llms-full.txt): every page below as Markdown.`,
    "",
    ...docs,
  ];

  return new Response(`${body.join("\n").trimEnd()}\n`, {
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "public, max-age=300",
    },
  });
}
