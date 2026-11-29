import type { Post } from "./types";

export const privacyChecklist: Post = {
  slug: "bug-reporting-widget-privacy-checklist",
  title: "A privacy checklist for adding a bug reporting widget to a B2B app",
  description:
    "Consent, masking, what should never be collected, processors and regions, retention and deletion, and what to tell your own customers before you ship a widget that records.",
  published: "2026-11-29",
  updated: "2026-11-29",
  keywords: [
    "bug reporting widget privacy",
    "session recording consent",
    "masking session replay",
    "in-app bug reporting B2B",
  ],
  body: `
A bug reporting widget that records the screen is, by design, a tool that collects personal data from inside your product. In a B2B app that data often belongs to your customers’ customers: names, invoices, support tickets, payroll rows. Your customers’ security teams will ask how you handle it, and they are right to.

This checklist is what we would want answered before shipping any widget that captures screen video, page replay, audio or logs. It applies whichever vendor you choose. It is practical guidance, not legal advice; if you process regulated data, involve your counsel and your DPO.

## 1. Consent and visibility

The first question is whether a person knows they are being recorded, and chose it.

- **Recording should start with a deliberate action.** A click on “Report a problem” and an explicit start, not passive recording of every session in the background. If a tool records continuously and lets users “send the last few minutes”, understand that everything was being captured before they decided to report.
- **Browser permission prompts are a floor, not a ceiling.** Screen and microphone capture in browsers go through permission prompts the user must accept. That proves the browser asked; it does not explain what will be stored. Show your own short notice first: what is recorded, what is hidden, where it goes and for how long.
- **The user must be able to stop.** A visible way to end the recording at any time, and a visible indicator while it runs.
- **Limit the surface.** Capturing a single tab is much narrower than capturing a window or the whole screen, where email, chat and other apps can appear. Prefer tools that restrict capture to the tab.

## 2. What to mask

Masking decides what never leaves the browser. Defaults matter more than options, because nobody configures every page.

### Masked by default

Check that these are hidden without any configuration:

- Every text-like form field: text, email, number, search, date, text areas and dropdown choices.
- Password, card number, CVC and one-time-code fields, hidden completely, including their length.
- Rich-text editors and \`contenteditable\` regions.
- Card numbers that appear in page text, not just in fields.
- Hidden inputs and anti-forgery tokens in meta tags.

### Masked when you mark it

Then find out how to hide the rest. Most tools use attributes on your HTML. In Showbug, for example:

- \`data-showbug-mask\` hides an element’s text but keeps its layout.
- \`data-showbug-block\` replaces an element with an empty box.
- \`data-mask-all-text\` on the script tag hides all page text, for pages where any visible text is sensitive.

Go through your app’s screens and list the ones that show data your customers would not want a vendor to see: a customer list, a payroll table, a medical note. Mark those elements, or keep the widget off those pages entirely.

### Know what masking does not cover

Be honest with yourself about the gaps, because they are where incidents happen:

- **Plain page text.** Names, balances and ticket contents are recorded as displayed unless you mark them.
- **Images, canvas and video.** Text drawn into pixels can’t be found by a DOM rule.
- **Audio.** If someone reads out a card number, it is in the audio. No tool can mask speech reliably in real time.
- **Where masking runs.** Masking in the browser before upload is much stronger than blurring on a server afterwards. Ask which one your vendor does, for both video and replay.

Our post on [screen recording vs. session replay](/blog/screen-recording-vs-session-replay) explains why video and replay need different masking techniques.

## 3. What should never be collected

Some data has almost no debugging value and a lot of risk. A widget should not collect it at all:

- **Request and response headers.** They carry cookies, bearer tokens and API keys.
- **Request and response bodies.** They carry the actual customer data. Method, address, status and timing are usually enough to debug a failed request.
- **Query strings.** They often carry tokens, emails and search terms. Origin and path are enough to identify a page.
- **Unredacted console output.** Logs regularly contain tokens, JWTs and email addresses. Look for pattern-based redaction and a length limit, and treat it as best effort.

If a tool collects any of these by default, ask why and whether it can be turned off.

## 4. Processors and regions

Every service that touches the data is a processor (or sub-processor) your customers may need to approve. Make a list:

- **Storage.** Where do recordings and replays live, in which cloud and which region?
- **AI providers.** If the tool transcribes, summarises or talks to the user, which model provider receives the audio, screenshots or logs, and under what terms?
- **Delivery targets.** Your tracker (Linear, GitHub, Jira), chat (Slack), email and any webhook receivers all receive parts of the report. Check what each one gets: often a summary and a link rather than the recording.

Then check that list against your own contracts. Many B2B customer agreements restrict sub-processors or data regions. If a vendor stores data in a region your customer can’t accept, the widget may need to stay off for that customer, or off entirely.

For reference, this is what Showbug uses today. Recordings and replays are stored in Amazon S3 in the Mumbai region (ap-south-1). OpenAI runs the voice agent and receives the user’s voice and reduced screenshots taken from the already-masked video, and later the transcript and diagnostics to write the summary. Your tracker, Slack channel or webhook receives the ticket text and a link that requires a dashboard sign-in. The full list is in the [privacy docs](/docs/privacy#processors).

## 5. Retention and deletion

Recordings are only useful for a short time. After a bug is fixed, the video is mostly risk.

- **Automatic expiry.** Recordings and replays should be deleted on a schedule without anyone remembering to do it. Showbug deletes them 30 days after upload and keeps the summary, transcript and diagnostics.
- **Per-session deletion.** You need to delete a single session on request, for example when a user asks or when something sensitive was captured by mistake.
- **Copies elsewhere.** Anything attached to a ticket in your tracker lives as long as the ticket. Prefer links to recordings over attachments, so deletion actually deletes.
- **Backups.** Ask how long deleted data survives in backups.

## 6. Access inside your own team

Not everyone who can see your tracker should see a customer’s screen.

- Recordings should be visible only to signed-in members of your organisation, with roles that decide who can delete or configure.
- Ticket links should require a sign-in to the recording tool, so a wide Linear or GitHub audience sees the text, not the video.
- Identifying the user (an id or account attached to the report) is useful for follow-up, but treat values supplied by your page as claims, not verified identity.

## 7. What to tell your own customers

Write this down before your customers ask:

1. **Your privacy policy and sub-processor list**, updated with the widget vendor and its processors.
2. **A short plain-language description** of what happens when a user clicks Report a problem: what is recorded, what is hidden, where it is stored and for how long.
3. **The pages where the widget runs and where it doesn’t.** Being able to say “it is not on the payroll pages” is reassuring and specific.
4. **How to opt out.** Per user, per workspace or per customer account, if your contracts need it.
5. **How to request deletion** of a recording.

If you sell to enterprises, expect a security questionnaire. The answers above cover most of the bug-reporting questions on one.

## The checklist, in one place

- Recording starts only after a deliberate click and a notice; the user can stop at any time.
- Capture is limited to one tab.
- Fields, editors, card numbers and hidden inputs are masked by default, in the browser.
- Sensitive screens are marked or excluded.
- Headers, bodies and query strings are never collected; console output is redacted.
- Every processor and region is listed and checked against your contracts.
- Recordings expire automatically, and single sessions can be deleted.
- Recordings are linked from tickets, not attached.
- Your privacy policy, sub-processor list and customer-facing description are updated.

A widget that passes this list is one you can explain to a customer’s security team in a single call.
`,
};
