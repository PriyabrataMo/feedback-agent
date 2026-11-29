import { connection } from "next/server";
import { DOC_SECTIONS } from "@/app/docs/_lib/pages";
import { POSTS } from "@/content/blog";
import { COMPARISONS } from "@/content/compare";
import { USE_CASES } from "@/content/use-cases";
import { publicApiUrl, publicOrigin } from "@/lib/server/data";

const PRODUCTION_API = "https://api.showbugai.com";

/** The API origin that customers call. Production's when this environment does not set one. */
function apiOrigin(): string {
  try {
    return publicApiUrl();
  } catch {
    return PRODUCTION_API;
  }
}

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
        `- [${name}](${site}${href}): ${description}`,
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
    "- Authenticate with an API token: send `Authorization: Bearer sbp_...`. An owner or admin creates one in the dashboard under Settings, API tokens. It belongs to one organisation, acts for its creator (never above admin) and is limited to its scopes.",
    "- The OpenAPI 3.1 document is the source of truth for the API: every operation, its id, the scope it needs, and its schemas. Operation ids are also the MCP tool names in snake_case (`listProjects` is `list_projects`).",
    "- Rate limit: 120 requests per minute per token. Read the `RateLimit-Remaining` header, and wait `Retry-After` seconds after a 429.",
    '- Errors are `{"error": {"code": "...", "message": "..."}}`: branch on `code`. Lists take `limit` and `cursor` and answer `nextCursor`. Send an `Idempotency-Key` header on creates so a retry cannot make a duplicate.',
    "",
    "## API, MCP and CLI",
    "",
    `- [OpenAPI document](${api}/api/v1/openapi.json): OpenAPI 3.1 description of every endpoint, with operation ids, required scopes, examples and error responses. Public, no token needed.`,
    `- [MCP endpoint](${api}/mcp): Model Context Protocol server over streamable HTTP (POST only), authenticated with the same Bearer token. Tools are named after the operation ids.`,
    `- [CLI](${site}/docs/cli): Run \`bunx @showbug/cli\` (command \`showbug\`). It reads \`SHOWBUG_TOKEN\` and prints JSON with \`--json\`.`,
    "",
    ...docs,
    "## Use cases",
    "",
    ...USE_CASES.map(
      (u) => `- [${u.title}](${site}/for/${u.slug}): ${u.description}`,
    ),
    "",
    "## Comparisons",
    "",
    ...COMPARISONS.map(
      (c) =>
        `- [Showbug vs ${c.name}](${site}/compare/${c.slug}): ${c.description}`,
    ),
    "",
    "## Blog",
    "",
    ...POSTS.map(
      (p) => `- [${p.title}](${site}/blog/${p.slug}): ${p.description}`,
    ),
  ];

  return new Response(`${body.join("\n").trimEnd()}\n`, {
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "public, max-age=300",
    },
  });
}
