/**
 * Comparison pages. Every statement about another product comes from that vendor's own public pages, listed in
 * `sources`, as read on `checked`. Recheck each quarter and bump `checked` when you do.
 */
export type Comparison = {
  slug: string;
  name: string;
  site: string;
  checked: string;
  /** One sentence: what the product is, in the vendor's terms. */
  summary: string;
  description: string;
  /** Rows of the table: [dimension, them, Showbug]. */
  rows: [string, string, string][];
  chooseThem: string[];
  chooseShowbug: string[];
  /** Where the other product is ahead today. */
  theyLead: string[];
  sources: { label: string; url: string }[];
};

const CHECKED = "2026-11-29";

/** Showbug's side, shared by every table. Kept in line with the landing page and /docs. */
const SB = {
  who: "Your customers, from a Report a problem button inside your web app. No extension and no account for the reporter.",
  install:
    "One script tag or the React component, with a list of allowed origins.",
  capture:
    "Video of the shared tab with audio, a DOM replay, console messages, fetch and XHR metadata (never headers or bodies), the last clicks, the page address and the browser.",
  voice:
    "The core of the product: the customer explains the problem out loud, and a voice agent that sees the screen asks follow-up questions.",
  ai: "A written summary, expected and actual, suggested steps, severity, area and frequency, drafted from the conversation and the session.",
  integrations:
    "Linear, GitHub Issues, Slack and signed webhooks, plus a REST API, CLI and MCP server. No Jira.",
  platforms:
    "Desktop Chrome. Edge should work but is untested. No Safari, Firefox or mobile.",
  hosting:
    "Recordings in Amazon S3, Mumbai (ap-south-1), deleted after 30 days. OpenAI runs the voice agent. No security attestations published yet.",
  pricing: "Not decided. Pre-launch, with early access from a waitlist.",
};

export const COMPARISONS: Comparison[] = [
  {
    slug: "jam",
    name: "Jam",
    site: "https://jam.dev",
    checked: CHECKED,
    summary:
      "Jam describes itself as “the smart screen recorder for software teams”: a Chrome extension, a Mac app and an iOS app that capture a bug with its developer logs.",
    description:
      "Showbug vs Jam (jam.dev): who files the report, what is captured, integrations, platforms and pricing, from Jam’s public pages. Choose by who reports your bugs.",
    rows: [
      [
        "Who files the report",
        "Mostly your own team, with the Chrome extension, Jam for Mac or the iOS app. Recording Links let anyone record their screen and send a Jam with “no browser extension, no account, no downloads”.",
        SB.who,
      ],
      [
        "How it is set up",
        "Install the extension or app. Recording Links are shareable URLs; console and network logs from them need a connected domain and Jam’s scripts.",
        SB.install,
      ],
      [
        "What is captured",
        "Screenshot, video, or an instant replay of up to the last 2 minutes; console logs, network requests, user events (clicks, navigation, typed input) and device metadata. By default Recording Links capture only the screen.",
        SB.capture,
      ],
      [
        "Voice",
        "Optional voiceover on recordings; transcription and captions are listed on the pricing page.",
        SB.voice,
      ],
      [
        "AI",
        "An AI summary of the issue with repro steps (Jam AI uses Google Gemini, per its security page). 30 summaries a month on Free, 200 on Team.",
        SB.ai,
      ],
      [
        "Integrations",
        "Linear, Jira, GitHub, GitLab, Slack, Notion, Azure DevOps, Asana, ClickUp; Zendesk, Intercom, Freshdesk, HubSpot, ServiceNow; Sentry, LogRocket, FullStory; webhooks and MCP.",
        SB.integrations,
      ],
      [
        "Platforms",
        "Chrome extension, Mac app, iOS app. Recording Links work in desktop Chrome, Edge, Firefox and Safari.",
        SB.platforms,
      ],
      [
        "Hosting and security",
        "Google Cloud, Central US. States SOC 2 Type II and GDPR compliance. Custom retention on Enterprise.",
        SB.hosting,
      ],
      [
        "Pricing",
        "Free ($0, 30 Jams a month); Team $14 per creator a month, billed yearly; Enterprise custom, with SAML SSO, audit logs and automatic data deletion.",
        SB.pricing,
      ],
    ],
    chooseThem: [
      "Most bugs are found by your own engineers, QA or product people, who can install an extension or app.",
      "You need Jira, or a help desk such as Zendesk or Intercom, connected today.",
      "You need capture in Safari or Firefox, or on a Mac desktop or an iPhone.",
      "You need a free tier, or a vendor with SOC 2 Type II today.",
    ],
    chooseShowbug: [
      "Most reports come from your customers, inside your signed-in web app, and you don’t want to send them a link or ask them to install anything.",
      "You want the customer to explain the problem in their own words, with follow-up questions asked before they submit.",
      "You want the recording, page replay, transcript and logs from the customer’s own session in one report, in Linear or GitHub.",
    ],
    theyLead: [
      "Many more integrations, including Jira and support desks.",
      "More platforms: Mac and iOS apps, and Recording Links in Safari and Firefox.",
      "A published free tier and published prices.",
      "Published SOC 2 Type II and GDPR statements.",
    ],
    sources: [
      { label: "Jam pricing", url: "https://jam.dev/pricing" },
      {
        label: "Creating a Jam (docs)",
        url: "https://jam.dev/docs/creating-a-jam",
      },
      {
        label: "Recording Links (docs)",
        url: "https://jam.dev/docs/recording-link",
      },
      {
        label: "Integrations overview (docs)",
        url: "https://jam.dev/docs/integrations-overview",
      },
      { label: "Security (docs)", url: "https://jam.dev/docs/security" },
      {
        label: "Chrome Web Store listing",
        url: "https://chromewebstore.google.com/detail/jam/iohjgamcilhbgmhbnllfolmkmmekfmci",
      },
    ],
  },
  {
    slug: "bugherd",
    name: "BugHerd",
    site: "https://bugherd.com",
    checked: CHECKED,
    summary:
      "BugHerd is a website feedback tool: clients and reviewers pin feedback to page elements, and it lands on a built-in task board.",
    description:
      "Showbug vs BugHerd: pinned website feedback and a Kanban board versus voice bug reports from inside a SaaS app. Capture, integrations, hosting and pricing, sourced.",
    rows: [
      [
        "Who files the report",
        "Clients, reviewers and website visitors. Guests need no account; a public feedback widget is on every plan.",
        SB.who,
      ],
      [
        "How it is set up",
        "A one-line JavaScript tag, or browser extensions for Chrome, Safari, Firefox and Edge with no code.",
        SB.install,
      ],
      [
        "What is captured",
        "A screenshot with the pin, annotations, the page element, browser, OS, screen resolution and URL; suggested text edits. “Session Replays & Console Logs” are listed on the Premium plan.",
        SB.capture,
      ],
      [
        "Voice",
        "Video feedback with audio commentary, capped at 1 minute per video, on every plan.",
        SB.voice,
      ],
      [
        "AI",
        "Auto-title generation, auto-tagging and similar task detection, marked beta; an MCP server (beta).",
        SB.ai,
      ],
      [
        "Where feedback goes",
        "Its own Kanban task board on every plan, plus two-way integrations with Jira, Asana, ClickUp, Monday.com, Trello, Linear, Productive and Teamwork (Jira and Linear from Premium), and GitHub, Slack, MS Teams, Zapier and more.",
        SB.integrations,
      ],
      [
        "Platforms",
        "Extensions for Chrome, Safari, Firefox and Edge; the sidebar is responsive on mobile websites.",
        SB.platforms,
      ],
      [
        "Hosting and security",
        "Heroku on AWS, us-east-1. SAML SSO and SCIM (SSO on Enterprise).",
        SB.hosting,
      ],
      [
        "Pricing (USD, billed yearly)",
        "Standard $42 a month, Studio $67, Premium $125, Enterprise custom. Unlimited guests and projects.",
        SB.pricing,
      ],
    ],
    chooseThem: [
      "You collect feedback on websites from clients and reviewers, for design review, content changes and QA before launch.",
      "Pinning feedback to the exact page element, and suggesting text edits in place, is what your reviewers need.",
      "You want a task board built in, or need Jira, Asana, Trello, ClickUp or Monday.com.",
      "Reviewers use Safari, Firefox or Edge.",
    ],
    chooseShowbug: [
      "The bugs are in a signed-in SaaS app, reported by your customers while they work, not by reviewers on a site.",
      "You want the customer’s spoken explanation with follow-up questions, plus a DOM replay and console and network logs from their session.",
      "Your backlog lives in Linear or GitHub and you don’t want another board.",
    ],
    theyLead: [
      "Precise visual feedback: pins on elements, annotations and text edit suggestions.",
      "A built-in task board and many more integrations, including Jira.",
      "Every major desktop browser, through extensions.",
      "Published prices and plans.",
    ],
    sources: [
      { label: "BugHerd features", url: "https://bugherd.com/features" },
      { label: "BugHerd pricing", url: "https://bugherd.com/pricing" },
      {
        label: "BugHerd integrations",
        url: "https://bugherd.com/integrations",
      },
      {
        label: "Video feedback",
        url: "https://bugherd.com/feature/video-feedback",
      },
      { label: "Browser extensions", url: "https://bugherd.com/extensions" },
      { label: "BugHerd security", url: "https://bugherd.com/security" },
    ],
  },
  {
    slug: "marker-io",
    name: "Marker.io",
    site: "https://marker.io",
    checked: CHECKED,
    summary:
      "Marker.io is a website feedback and bug reporting tool: clients, QA and end users report through a widget with annotated screenshots, and reports sync to your project tool.",
    description:
      "Showbug vs Marker.io: an annotated-screenshot feedback widget versus voice bug reports with follow-up questions. Capture, integrations, hosting and pricing, sourced.",
    rows: [
      [
        "Who files the report",
        "Clients, stakeholders, website visitors and end users, through a widget, free and without an account. Widget visibility can be limited, for example to signed-in users.",
        SB.who,
      ],
      [
        "How it is set up",
        "A code snippet, the WordPress plugin, Google Tag Manager, or the Chrome and Firefox extensions.",
        SB.install,
      ],
      [
        "What is captured",
        "A screenshot with arrows, shapes and text; browser, OS, screen size and URL on every report. Console logs, network requests and a session replay of the last few minutes (the page says both 2.5 and 3) from the Team plan.",
        SB.capture,
      ],
      [
        "Voice",
        "Not described as a capture option on the feature, pricing and security pages we read (the homepage shows a “Voice message” in an illustration).",
        SB.voice,
      ],
      [
        "AI",
        "AI translation, Magic Rewrite and automatic issue titles; an MCP server so AI agents can read reports.",
        SB.ai,
      ],
      [
        "Integrations",
        "Jira (from Team), Linear, GitHub, GitLab, Trello, Asana, ClickUp, Notion, Azure DevOps, Zendesk, Intercom, Slack, webhooks (Business) and more. Status syncs from the connected tool back to Marker.io.",
        SB.integrations,
      ],
      [
        "Platforms",
        "Widget for “all modern browsers”; screenshots on desktop, tablet and mobile sites. Extensions for Chrome and Firefox.",
        SB.platforms,
      ],
      [
        "Hosting and security",
        "AWS in Ireland (EU). States SOC 2 Type II and GDPR compliance. SAML SSO and sensitive-data masking on Business.",
        SB.hosting,
      ],
      [
        "Pricing (billed yearly)",
        "Starter $39 a month, Team $149, Agency $99 for eligible agencies, Business custom. Unlimited free reporters.",
        SB.pricing,
      ],
    ],
    chooseThem: [
      "Agencies and QA teams collecting visual feedback with annotated screenshots from clients.",
      "You need Jira, Azure DevOps or a help desk, or many trackers at once.",
      "You need EU hosting or SOC 2 Type II today.",
      "Reporters use browsers other than Chrome.",
    ],
    chooseShowbug: [
      "You want customers to explain a problem out loud, with follow-up questions, instead of annotating a screenshot.",
      "You want a video of the tab with the customer’s voice, a replay and the logs, together with a drafted summary and steps.",
      "Reports go to Linear or GitHub and you are fine with desktop Chrome for now.",
    ],
    theyLead: [
      "Annotated screenshots and a mature widget for client feedback.",
      "Many more integrations, including Jira and Azure DevOps.",
      "EU hosting and a published SOC 2 Type II statement.",
      "Wider browser support and published prices.",
    ],
    sources: [
      { label: "Marker.io pricing", url: "https://marker.io/pricing" },
      {
        label: "Marker.io integrations",
        url: "https://marker.io/integrations",
      },
      {
        label: "Session replay",
        url: "https://marker.io/features/session-replay",
      },
      {
        label: "Website feedback widget",
        url: "https://marker.io/features/website-feedback-widget",
      },
      {
        label: "Website feedback tool",
        url: "https://marker.io/website-feedback-tool",
      },
      { label: "Marker.io security", url: "https://marker.io/security" },
    ],
  },
  {
    slug: "usersnap",
    name: "Usersnap",
    site: "https://usersnap.com",
    checked: CHECKED,
    summary:
      "Usersnap is a customer feedback platform: bug reports, surveys such as NPS and CSAT, feature requests and roadmaps, collected through in-app widgets.",
    description:
      "Showbug vs Usersnap: a full customer feedback suite versus a focused voice bug reporting widget. Capture, surveys, integrations, hosting and pricing, sourced.",
    rows: [
      [
        "Who files the report",
        "End users, through a feedback button or menu in your site or app; a Chrome and Firefox extension; a mobile SDK on Premium and Enterprise (without visual feedback).",
        SB.who,
      ],
      [
        "How it is set up",
        "One code snippet launches widgets and menus; also a WordPress plugin.",
        SB.install,
      ],
      [
        "What is captured",
        "Annotated screenshots, screen and audio recording, JavaScript and network errors, and browser, device, location and URL. Session replay is not mentioned on the pages we read.",
        SB.capture,
      ],
      [
        "Beyond bug reports",
        "CSAT, NPS, CES and micro-surveys, feature request boards with upvotes, roadmaps and a changelog.",
        "None. Showbug collects problem reports only: no surveys, votes or roadmaps.",
      ],
      [
        "AI",
        "AI feedback analysis, labelling and sentiment (Professional and up, or an add-on); Usersnap says it uses Anthropic’s model as a technology provider.",
        SB.ai,
      ],
      [
        "Integrations",
        "Jira, Azure DevOps, Asana and Linear (two-way), Zendesk, Slack, Microsoft Teams, ServiceNow, Salesforce, Zapier, webhooks and a REST API (webhooks and API on Premium and up). “50+ tools”.",
        SB.integrations,
      ],
      [
        "Hosting and security",
        "AWS in Frankfurt (eu-central-1); all data stored in the EU. States GDPR compliance. SSO on Enterprise.",
        SB.hosting,
      ],
      [
        "Pricing (EUR, per month)",
        "Starter €49, Growth €129, Professional €219, Premium €459, Enterprise custom.",
        SB.pricing,
      ],
    ],
    chooseThem: [
      "You want one platform for bug reports, surveys, NPS, feature requests and a public roadmap.",
      "You need EU-only hosting, a mobile SDK, or Jira and ServiceNow today.",
      "Product and research teams need AI analysis across many feedback channels.",
    ],
    chooseShowbug: [
      "You want a focused bug reporting widget, not a feedback suite.",
      "You want the customer to talk through the problem with follow-up questions, and a report with a DOM replay and logs from their session.",
      "Your engineers work in Linear or GitHub and want a ticket they can act on without a follow-up email.",
    ],
    theyLead: [
      "A full feedback suite: surveys, NPS, feature votes, roadmaps and a changelog.",
      "EU hosting, a mobile SDK and many more integrations, including Jira.",
      "Published prices and plans.",
    ],
    sources: [
      { label: "Usersnap features", url: "https://usersnap.com/features" },
      {
        label: "Website bug reporting",
        url: "https://usersnap.com/features/website-bug-reporting",
      },
      { label: "Usersnap pricing", url: "https://usersnap.com/pricing" },
      {
        label: "Usersnap integrations",
        url: "https://usersnap.com/integrations",
      },
      { label: "AI features", url: "https://usersnap.com/ai-features" },
      { label: "Usersnap security", url: "https://usersnap.com/security" },
    ],
  },
];

export const comparison = (slug: string) =>
  COMPARISONS.find((c) => c.slug === slug);
