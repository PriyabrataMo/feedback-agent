import type { Post } from "./types";

export const linear: Post = {
  slug: "customer-bug-reports-to-linear",
  title:
    "Sending customer bug reports straight into Linear, with replay and console logs",
  description:
    "Why your tracker should receive structured reports, how to map fields such as severity to Linear priority, why evidence belongs behind a link, and how to avoid duplicate issues.",
  published: "2026-11-29",
  updated: "2026-11-29",
  keywords: [
    "Linear bug reporting widget",
    "Linear bug report from customers",
    "Linear integration",
    "bug report webhook",
  ],
  body: `
Many teams that use Linear keep customer bug reports somewhere else: a support inbox, a Slack channel, a spreadsheet. Someone copies the good ones into Linear by hand. That copy step is where context gets lost, where duplicates appear, and where a report waits for days because the person who triages it is busy.

Sending reports straight into Linear removes the copy step. It only works, though, if what arrives is structured enough to triage. This post covers what that structure looks like, how to map fields, why evidence should be linked rather than attached, how to stop duplicates, and how to set it up with Showbug.

## Why the tracker should get structured reports

A Linear issue is where engineering actually works. If a customer report reaches Linear with a clear title, the expected and actual behaviour, steps and a priority, it can be triaged in the same pass as every other issue. If it arrives as a forwarded email, someone has to rewrite it first.

Structure also makes reports comparable. When every customer report has the same sections, you can scan ten of them in a minute, spot the two that describe the same failure, and sort the rest by priority. Free text resists all of that.

A useful issue body for a customer bug has, in this order:

1. **A one-line title** that names the symptom and where it happens: “Invoice export fails when line items are empty”, not “Export bug”.
2. **A short summary** of what the customer was trying to do and what went wrong.
3. **Expected and actual**, as two separate lines.
4. **Steps to reproduce**, numbered, and marked as suggested if they were inferred rather than confirmed.
5. **Context**: the page address, the browser, the customer’s account or user id, how often it happens.
6. **Selected evidence**: the console error and the failed request that look relevant, inline, so the engineer sees them without clicking.
7. **A link to the full session**: recording, replay, transcript and complete logs.

Linear issue descriptions are Markdown, so headings, lists and code blocks render properly. Use them: a stack trace in a code block is far easier to read than one wrapped into a paragraph.

## Field mapping

The most important mapping decisions are small ones made once.

### Severity to priority

Linear has five priority levels: Urgent, High, Medium, Low and No priority. If your reports carry a severity, map it directly so triage starts from a sensible default:

- critical → Urgent
- high → High
- medium → Medium
- low → Low

Treat that mapping as a starting point, not a decision. A customer’s severity reflects how much it hurts them; your team’s priority also weighs how many customers are affected and what else is in flight. The mapping saves a click on most issues and gets overridden on the rest.

### Team, project and labels

Pick one Linear team to receive customer reports. If you split by product area, route by project rather than by team, so the intake stays in one place. A label such as “customer-report” makes the whole stream filterable, which helps when you want to measure it later.

If your team uses Linear’s Triage, customer reports are a natural fit for it: they arrive, someone accepts, merges or declines them, and only accepted issues enter the backlog.

### Title and steps

Write the title from the symptom and the location. Avoid titles that start with the customer’s name or the word “bug”: they make search and duplicate detection worse. If steps were inferred from a recording or a conversation, say so in the heading (“Suggested steps to reproduce”). An engineer who knows they are a draft will verify them; one who thinks they are confirmed may waste time on a wrong path.

## Link evidence, don’t attach it

It is tempting to attach the video and the full logs to the issue. Usually it is better not to:

- **Access control.** A Linear workspace is often visible to more people than should see a customer’s screen. A link that requires signing in to your bug reporting tool keeps recordings behind your own access rules.
- **Retention.** Recordings should be deleted after a while. An attachment copied into Linear lives as long as the issue does, which might be years. A link can expire with the recording while the issue text stays.
- **Size and noise.** A full console log is hundreds of lines. Put the one or two relevant errors inline and link the rest.

The issue should stand on its own for triage: title, summary, expected, actual, steps and the key error. The link is for the engineer who picks it up.

## Avoiding duplicate issues

Duplicates come from two very different places, and they need different fixes.

### Duplicates from retries

When an integration creates an issue and the response is lost (a timeout, a network blip), a naive retry creates a second issue. The fix is idempotency: the integration should check whether it already created an issue for this report before creating another, or use an idempotency key that the tracker or the integration honours. Ask any tool you connect to Linear how it handles a retry after a lost response.

### Duplicates from different customers

Five customers hitting the same bug produce five reports. That is useful signal: it tells you how many people are affected. Keep it, but merge the issues. Linear lets you mark an issue as a duplicate of another, which keeps the reports linked to the original. Clear, symptom-first titles make the duplicates much easier to spot in Triage.

## Setting it up with Showbug

Showbug creates a Linear issue for every finished report. The setup takes three steps, described in full in the [integrations docs](/docs/integrations).

1. **Connect Linear once for your organisation.** Under Settings → Integrations, choose Connect Linear (OAuth, where offered) or paste a personal API key from Linear → Settings → Security & access.
2. **Add a destination to a project.** On the project’s Integrations page, pick the Linear connection and the team reports should go to. You can also pick a Linear project and labels.
3. **Test it.** Test connection checks the credentials, and the result stays on the card. A test also shows in the project’s delivery log.

From then on, each report becomes an issue with the title and the full Markdown description: summary, expected and actual, suggested steps, severity, area and frequency, the page address, the identified user, the browser, a transcript excerpt, console errors, failed requests, the last clicks and a link back to the session. Severity sets the priority with the mapping above. The [tickets docs](/docs/tickets) show exactly what an issue contains.

Some details that matter in practice:

- **Retries don’t duplicate.** A delivery is retried when Linear times out or answers with a rate limit or a server error, and a retry after a lost answer finds the issue it already made instead of creating a second one.
- **The session link needs a sign-in.** People who can see your Linear workspace but are not members of your Showbug organisation see the issue text, not the recording.
- **Reports made before you connected aren’t lost.** A session page offers Send to connected trackers for a report that finished before Linear was connected.
- **You can send to more than one place.** A project can have several destinations at once, for example a Linear team and a Slack channel for high-severity reports, or a [signed webhook](/docs/integrations) into your own system.

If your team works in GitHub instead, the same flow creates GitHub issues, with a hidden marker in each issue so a retry never makes a duplicate. Jira is not supported today.

## A short checklist

- One intake team or project in Linear for customer reports, plus a label.
- Severity mapped to priority as a default, overridden freely.
- Symptom-first titles, and steps marked as suggested when they are inferred.
- Key evidence inline; full recording behind a link with its own access control and retention.
- Idempotent delivery, so retries never create duplicates.
- Duplicates from different customers merged, not deleted, so you keep the count.

Done this way, a customer report arrives in Linear looking like an issue your own team would write, and triage takes seconds instead of a support thread.
`,
};
