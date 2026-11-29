import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Ol, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/tickets");

const TOC = [
  ["how", "How a ticket is made"],
  ["connect", "Connecting a tracker"],
  ["linear", "Linear"],
  ["github", "GitHub Issues"],
  ["failures", "When a ticket fails"],
] as const;

export default function TicketsPage() {
  return (
    <DocPage href="/docs/tickets" toc={TOC}>
      <Section id="how" title="How a ticket is made">
        <Ol>
          <li>The user clicks Done (or the session ends another way).</li>
          <li>
            Showbug writes a title, a summary, what was expected and what
            happened, steps to reproduce, a severity, an area and how often it
            happens, from the transcript and the page diagnostics. It does this
            for every session, whether or not a tracker is connected, so the
            report is readable in the dashboard either way.
          </li>
          <li>
            Each tracker connected to the project gets one issue with that text,
            the page, the identified user, the browser, a transcript excerpt,
            console errors, failed requests, the last clicks and a link to the
            session.
          </li>
          <li>
            The link to the issue appears on the session page (an{" "}
            <C>Open ticket</C> button in the header, and the Ticket section of
            the Details tab) and in the project’s delivery log.
          </li>
        </Ol>
        <p>
          The steps are derived from the conversation and the page activity.
          Check them against the recording before acting on them.
        </p>
      </Section>

      <Section id="connect" title="Connecting a tracker">
        <p>
          A Linear workspace or a GitHub account is connected once for your
          organisation, under <C>Settings</C> → <C>Integrations</C>. Then each
          project, on its own <C>Integrations</C> page, picks a connection and
          the team or repository its reports go to. A project can have several
          destinations at once, for example a Linear team and a webhook. See{" "}
          <A href="/docs/integrations">Integrations</A> for how to connect each
          one, the delivery log, retries and webhook verification.
        </p>
        <Callout title="No tracker yet?">
          <p>
            Reports are still recorded and summarised. On a session’s page the
            Ticket section says no tracker is connected, with a{" "}
            <C>Connect a tracker</C> button for admins. Once one is connected,{" "}
            <C>Send to connected trackers</C> sends the report that was made
            before it.
          </p>
        </Callout>
      </Section>

      <Section id="linear" title="Linear">
        <Ul>
          <li>
            Each report becomes an issue in the Linear team you pick, with the
            title and the full Markdown description. You can also pick a Linear
            project and labels.
          </li>
          <li>
            Severity sets the priority: critical → Urgent, high → High, medium →
            Medium, low → Low.
          </li>
          <li>
            A retry after a lost answer finds the issue it already made instead
            of creating a second one.
          </li>
        </Ul>
      </Section>

      <Section id="github" title="GitHub Issues">
        <Ul>
          <li>
            Each report becomes an issue in the repository you pick, with the
            labels you choose.
          </li>
          <li>
            The issue ends with a hidden marker. Before creating an issue again
            after a failure, Showbug looks for that marker, so a retry never
            makes a duplicate.
          </li>
        </Ul>
      </Section>

      <Section id="failures" title="When a ticket fails">
        <Ul>
          <li>
            A delivery is tried up to 12 times, spread over several hours, when
            the tracker or your endpoint times out, is unreachable, or answers
            with 408, 425, 429 or a 5xx. Credentials the tracker refuses, a
            GitHub token without access to the repository (403), a repository it
            cannot see (404) or an issue GitHub rejects (422) fail at once, with
            what to fix. A GitHub rate limit is tried again when GitHub says.
            Another 4xx answer is permanent and stops after 3 tries.
          </li>
          <li>
            A failed ticket shows its reason in a red banner on the session
            page. Admins and owners can <C>Retry ticket</C> there, or retry one
            delivery from the delivery log. The same idempotency key is used, so
            nothing is created twice.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
