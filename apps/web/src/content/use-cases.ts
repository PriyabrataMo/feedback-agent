/** Use-case pages (/for/<slug>), one per ideal customer profile. Claims stay inside the landing page and /docs. */
export type UseCase = {
  slug: string;
  /** Footer label. */
  nav: string;
  title: string;
  description: string;
  kicker: string;
  h1: string;
  lead: string;
  pains: { title: string; body: string }[];
  steps: { title: string; body: string }[];
  /** Questions this buyer asks, with honest answers. */
  questions: { q: string; a: string }[];
  /** What does not fit yet, said plainly. */
  limits: string[];
  related: { href: string; label: string }[];
};

export const USE_CASES: UseCase[] = [
  {
    slug: "saas-product-teams",
    nav: "SaaS product teams",
    title: "Bug reporting for SaaS product teams",
    description:
      "Every customer bug becomes a ticket your engineers can act on, with replay, console, network and steps, in Linear or GitHub. No follow-up emails.",
    kicker: "For SaaS product teams",
    h1: "Customer bug reports your engineers can act on, without the follow-up email",
    lead: "Showbug adds a Report a problem button to your web app. Customers talk through what went wrong, a voice agent asks what a developer would, and the report lands in Linear or GitHub Issues with the recording, page replay, console and network logs and suggested steps.",
    pains: [
      {
        title: "“Can’t reproduce”",
        body: "The report says what broke, not which record, which filter or what happened just before. Engineers burn time reconstructing it, or close it.",
      },
      {
        title: "Triage by archaeology",
        body: "Whoever triages reads a support thread, a screenshot and a Slack message to work out what the customer meant, then rewrites it as an issue.",
      },
      {
        title: "Support re-asking users",
        body: "Every clarifying question is another round-trip with a customer who wanted to get back to work, and some never answer.",
      },
    ],
    steps: [
      {
        title: "Add the button",
        body: "One script tag with your project’s public key, or the React component. The loader is about 7 KB compressed; the recorder loads only when someone starts a report.",
      },
      {
        title: "Customers explain it out loud",
        body: "They share the tab and the microphone and describe the problem. The agent asks what they expected, how often it happens and what they did just before.",
      },
      {
        title: "Engineering gets one issue",
        body: "A title, summary, expected and actual, suggested steps and a severity mapped to priority, with the console errors and failed requests inline and a link to the full session.",
      },
    ],
    questions: [
      {
        q: "Will our users actually talk?",
        a: "Some won’t, and that is fine: it is a hypothesis we are testing with design partners. The report still carries the recording, replay and logs from the session, so even a short explanation comes with evidence.",
      },
      {
        q: "Which trackers does it work with?",
        a: "Linear and GitHub Issues, connected once for your organisation and chosen per project, plus Slack and signed webhooks. Jira is not supported yet.",
      },
      {
        q: "Does it slow down our app?",
        a: "The loader is about 7 KB compressed and loads asynchronously. The recording code downloads only after a click on Start recording.",
      },
      {
        q: "What does it cost?",
        a: "Pricing has not been decided. We are measuring the cost and usefulness of completed reports with design partners first.",
      },
    ],
    limits: [
      "Desktop Chrome only today; Edge should work but is untested. The button is hidden where recording is not possible.",
      "No Jira yet.",
      "Pre-launch: access is by invitation from the waitlist.",
    ],
    related: [
      {
        href: "/blog/customer-bug-reports-to-linear",
        label: "Sending customer bug reports straight into Linear",
      },
      {
        href: "/blog/customer-bug-reports-missing-context",
        label: "Why customer bug reports say “it doesn’t work”",
      },
      { href: "/compare/jam", label: "Showbug vs Jam" },
      { href: "/docs/quick-start", label: "Quick start" },
    ],
  },
  {
    slug: "b2b-customer-success",
    nav: "B2B customer success",
    title: "Bug reporting for B2B customer success teams",
    description:
      "Let your clients explain the problem in their own words and show them it was heard: a complete ticket for engineering, without a support call.",
    kicker: "For B2B customer success",
    h1: "Let clients explain the problem in their own words, and show them it was heard",
    lead: "When a client hits a problem in your product, they click Report a problem and talk it through. Showbug asks the questions your engineers would, so the client explains once, and your team gets a complete ticket instead of an escalation.",
    pains: [
      {
        title: "Clients feel ignored",
        body: "A report disappears into a queue, nobody confirms what was understood, and the next time it comes up is on the account call.",
      },
      {
        title: "Tickets bounce",
        body: "Customer success forwards a description, engineering asks for details, CS goes back to the client. Each hop adds days and frustration.",
      },
      {
        title: "Renewal risk",
        body: "Small problems that drag on become the story a client tells about your product. Escalations rarely start with the bug; they start with the silence.",
      },
    ],
    steps: [
      {
        title: "The client talks, once",
        body: "They describe the problem while sharing the tab. The agent clarifies what they expected and what happened, in the moment, so nobody has to call them back for details.",
      },
      {
        title: "Your team gets the full picture",
        body: "The recording with their voice, a page replay, the transcript, console and network logs, and a written summary, attached to the account you identify.",
      },
      {
        title: "Engineering gets a ticket",
        body: "In Linear, GitHub Issues or your own system through a signed webhook, and in a Slack channel for high and critical reports if you want.",
      },
    ],
    questions: [
      {
        q: "Is the client asked before anything is recorded?",
        a: "Yes. Nothing is recorded until they click Start recording and approve the browser’s tab-sharing and microphone prompts. The consent panel says what is recorded and hidden first, and they can stop at any time.",
      },
      {
        q: "What is hidden from the recording?",
        a: "Text fields, editors, card numbers and elements you mark are painted over in the video and masked in the replay. Other page text, such as names and balances, is recorded as shown unless you mark it or turn on masking for all text.",
      },
      {
        q: "Where is the data stored, and for how long?",
        a: "Recordings and replays are stored in Amazon S3 in the Mumbai region (ap-south-1) and deleted after 30 days. An admin can delete a session at any time.",
      },
      {
        q: "Who processes the data?",
        a: "OpenAI runs the voice agent and writes the summary. Your tracker, Slack channel or webhook receives the ticket text with a link that needs a dashboard sign-in. The privacy docs list exactly what each one receives.",
      },
    ],
    limits: [
      "No SAML SSO, no choice of data region and no configurable retention yet. If your clients’ security reviews require them, Showbug is not a fit today.",
      "Desktop Chrome only, so clients on other browsers won’t see the button.",
      "Keep the widget off screens with regulated data, such as payment, health or banking details.",
    ],
    related: [
      {
        href: "/blog/support-to-engineering-handoff",
        label: "Making customers feel heard when something breaks",
      },
      {
        href: "/blog/bug-reporting-widget-privacy-checklist",
        label: "A privacy checklist for bug reporting widgets in B2B apps",
      },
      { href: "/compare/usersnap", label: "Showbug vs Usersnap" },
      { href: "/docs/privacy", label: "Privacy and masking" },
    ],
  },
  {
    slug: "agencies",
    nav: "Agencies",
    title: "Bug reporting for agencies and dev shops",
    description:
      "Hand clients a Report a problem button for UAT. They talk; you get reproducible issues in the client’s repository, one project per client.",
    kicker: "For agencies and dev shops",
    h1: "Give clients a Report a problem button for UAT, and get reproducible issues back",
    lead: "Instead of a WhatsApp message or an email with a list of things that are “broken”, your client clicks Report a problem in the app you built and explains it out loud. You get an issue in that client’s repository with the recording, replay and logs.",
    pains: [
      {
        title: "Vague bug lists",
        body: "UAT feedback arrives as a spreadsheet, an email thread or chat messages with no page, no steps and no browser.",
      },
      {
        title: "UAT drags on",
        body: "Each unclear item costs a call or a round of messages. A two-week acceptance phase stretches to a month.",
      },
      {
        title: "Scope arguments",
        body: "Without a recording of what the client did and expected, “bug” and “change request” are hard to tell apart.",
      },
    ],
    steps: [
      {
        title: "One project per client",
        body: "Each project has its own public key, its own allowed domains, such as a client’s staging site, and its own destinations.",
      },
      {
        title: "The client reports as they test",
        body: "They click the button, share the tab and talk. The agent asks what they expected, so the expected behaviour is on record.",
      },
      {
        title: "Issues land where you work",
        body: "In the client’s GitHub repository or Linear team, with a summary, suggested steps, console errors, failed requests and a link to the session.",
      },
    ],
    questions: [
      {
        q: "Do clients need an account?",
        a: "No. Anyone on an allowed origin can report. You can attach your own user id with Showbug.identify() to know which client contact filed it.",
      },
      {
        q: "Can we change the button?",
        a: "Yes: its words, its colour and the side it sits on, with attributes on the script tag.",
      },
      {
        q: "Can we keep each client’s reports separate?",
        a: "Yes. Each project sends to its own destinations, so one client’s reports go to their repository or team and never to another’s.",
      },
    ],
    limits: [
      "No per-client billing or white-label widget yet.",
      "Desktop Chrome only. If your client tests in Safari or on phones, they won’t see the button.",
      "Pre-launch: access is by invitation from the waitlist.",
    ],
    related: [
      { href: "/compare/marker-io", label: "Showbug vs Marker.io" },
      { href: "/compare/bugherd", label: "Showbug vs BugHerd" },
      {
        href: "/blog/screen-recording-vs-session-replay",
        label: "Screen recording vs. session replay",
      },
      { href: "/docs/configuration", label: "Configuration" },
    ],
  },
];

export const findUseCase = (slug: string) =>
  USE_CASES.find((u) => u.slug === slug);
