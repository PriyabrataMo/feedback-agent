import type { Metadata } from "next";

export type DocLink = { href: string; title: string; description: string };

/** The docs, in reading order. The nav, the page titles and prev/next all come from here. */
export const DOC_SECTIONS: { title: string; pages: DocLink[] }[] = [
  {
    title: "Get started",
    pages: [
      {
        href: "/docs",
        title: "Overview",
        description:
          "What Showbug does, what it records and how a report reaches your team.",
      },
      {
        href: "/docs/quick-start",
        title: "Quick start",
        description:
          "From sign-in to your first report in Linear or GitHub in about five minutes.",
      },
      {
        href: "/docs/install",
        title: "Install",
        description:
          "Add the widget with a script tag, in React, or in a Next.js App Router app.",
      },
    ],
  },
  {
    title: "Configure",
    pages: [
      {
        href: "/docs/configuration",
        title: "Configuration",
        description:
          "Every script attribute, React prop and project setting, with its default.",
      },
      {
        href: "/docs/privacy",
        title: "Privacy and masking",
        description:
          "What is recorded, what is hidden by default, and how to mask more.",
      },
    ],
  },
  {
    title: "Dashboard",
    pages: [
      {
        href: "/docs/sessions",
        title: "Sessions and replay",
        description:
          "What a recorded session shows, triage, comments and mentions, and the Insights page.",
      },
      {
        href: "/docs/tickets",
        title: "Tickets",
        description:
          "What a report becomes in Linear or GitHub, and what is in the ticket.",
      },
      {
        href: "/docs/integrations",
        title: "Integrations",
        description:
          "Connect Linear, GitHub Issues, Slack or a webhook to a project, read the delivery log, and verify a webhook.",
      },
      {
        href: "/docs/team",
        title: "Team",
        description:
          "Members, invites, what each role can do, and the notification emails each person chooses.",
      },
      {
        href: "/docs/api-keys",
        title: "API keys and security",
        description:
          "Public keys, allowed origins, rotating a key and pausing a project.",
      },
    ],
  },
  {
    title: "Automate",
    pages: [
      {
        href: "/docs/api-tokens",
        title: "API tokens",
        description:
          "Give a script, CI job or AI agent its own credential, and choose what it may do.",
      },
      {
        href: "/docs/rest-api",
        title: "REST API",
        description:
          "Base URL, authentication, errors, pagination and every endpoint, with curl examples.",
      },
      {
        href: "/docs/cli",
        title: "CLI",
        description:
          "Manage projects, keys, integrations and sessions from a terminal or a CI job.",
      },
      {
        href: "/docs/mcp",
        title: "MCP server",
        description:
          "Let Claude Code, Cursor and other AI agents manage your Showbug account.",
      },
    ],
  },
  {
    title: "Reference",
    pages: [
      {
        href: "/docs/limits",
        title: "Limits and quotas",
        description:
          "Per-project limits, their defaults and ranges, and the fixed platform limits.",
      },
      {
        href: "/docs/troubleshooting",
        title: "Troubleshooting",
        description:
          "The button does not appear, reports or tickets do not arrive, webhooks or Slack fail, missing emails, sign-in and invites.",
      },
      {
        href: "/docs/faq",
        title: "FAQ",
        description:
          "Where data is stored, how long it is kept, and other common questions.",
      },
      {
        href: "/docs/changelog",
        title: "Changelog",
        description: "What changed in each release, from GitHub Releases.",
      },
    ],
  },
];

export const DOC_PAGES = DOC_SECTIONS.flatMap((s) => s.pages);

export function docPage(href: string): DocLink {
  const page = DOC_PAGES.find((p) => p.href === href);
  if (!page) throw new Error(`Unknown docs page ${href}`);
  return page;
}

export function docMetadata(href: string): Metadata {
  const { title, description } = docPage(href);
  const social = { title: `${title} · Showbug docs`, description };
  return {
    title: `${title} · Docs`,
    description,
    alternates: { canonical: href },
    openGraph: { ...social, type: "article", url: href },
    twitter: { ...social, card: "summary_large_image" },
  };
}
