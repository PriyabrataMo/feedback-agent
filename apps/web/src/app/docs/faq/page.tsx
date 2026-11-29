import { DocPage } from "../_components/doc-page";
import { A, C, Section } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/faq");

const TOC = [
  ["storage", "Where is the data stored?"],
  ["retention", "How long is it kept?"],
  ["delete", "Can we delete a session?"],
  ["access", "Who can see recordings?"],
  ["passive", "Does it record without a click?"],
  ["accounts", "Do our users need an account?"],
  ["performance", "Will it slow down our site?"],
  ["browsers", "Which browsers work?"],
  ["customise", "Can we change the button?"],
  ["slack", "Does it post to Slack or send email?"],
  ["automate", "Can we set it up from code or an AI agent?"],
] as const;

export default function FaqPage() {
  return (
    <DocPage href="/docs/faq" toc={TOC}>
      <Section id="storage" title="Where is the data stored?">
        <p>
          Video recordings and page replays are stored in Amazon S3 in the{" "}
          <strong>Asia Pacific (Mumbai) region, ap-south-1</strong>, in a
          private bucket encrypted at rest. Each organisation’s files sit under
          their own prefix. Session details (transcript, diagnostics, summary
          and ticket status) are kept in Showbug’s database.
        </p>
      </Section>

      <Section id="retention" title="How long is it kept?">
        <p>
          Up to <strong>90 days</strong> on every plan, and 90 days unless you
          choose less. An owner picks 10, 15, 30, 45, 60 or 90 days in{" "}
          <strong>Settings → Data retention</strong>. Older sessions are deleted
          automatically within a day, with their recording, replay, transcript,
          summary and ticket log. Tickets already created in Linear or GitHub
          stay where they are.
        </p>
        <p>
          Need longer? Longer retention is available on request:{" "}
          <A href="mailto:support@showbugai.com">contact us</A>.
        </p>
      </Section>

      <Section id="delete" title="Can we delete a session?">
        <p>
          Yes. An admin or owner opens the session and chooses{" "}
          <strong>Delete session</strong>. The recording, replay, transcript,
          summary and ticket log are deleted for good. Tickets already created
          in Linear or GitHub stay where they are. To delete all of a project’s
          data, ask your Showbug contact.
        </p>
      </Section>

      <Section id="access" title="Who can see recordings?">
        <p>
          Only signed-in members of your organisation, in any role. Ticket links
          point back to the dashboard, so people who only have access to your
          tracker see the ticket text but not the recording. See{" "}
          <A href="/docs/team">Team</A>.
        </p>
      </Section>

      <Section id="passive" title="Does it record without a click?">
        <p>
          No. Nothing is sent until the user clicks Start recording and allows
          tab sharing and the microphone. Before that the loader only keeps
          recent console and network activity in the page’s memory. See{" "}
          <A href="/docs/privacy">Privacy and masking</A>.
        </p>
      </Section>

      <Section id="accounts" title="Do our users need an account?">
        <p>
          No. Anyone on an allowed origin can report. Use{" "}
          <C>Showbug.identify()</C> to attach your own user id.
        </p>
      </Section>

      <Section id="performance" title="Will it slow down our site?">
        <p>
          The loader is about 8 KB compressed and loads asynchronously. The
          recorder downloads only after a click on Start recording. While a
          report runs, the tab is being recorded, which uses some CPU.
        </p>
      </Section>

      <Section id="browsers" title="Which browsers work?">
        <p>
          Desktop Chrome. Other Chromium browsers that can share a single tab,
          such as Edge, should work but are not tested. On phones, tablets and
          browsers that cannot record, the button is hidden.
        </p>
      </Section>

      <Section id="customise" title="Can we change the button?">
        <p>
          Yes. Attributes on the script tag set the button’s words (
          <C>data-label</C>), its colour (<C>data-color</C>) and the side it
          sits on (<C>data-position</C>). See{" "}
          <A href="/docs/configuration#script">Configuration</A>.
        </p>
      </Section>

      <Section id="slack" title="Does it post to Slack or send email?">
        <p>
          Both. A project can post its reports to a Slack channel, every report
          or only the high and critical ones; see{" "}
          <A href="/docs/integrations#slack">Slack</A>. Showbug also emails
          members about new reports (by default only high and critical ones),
          failing integrations and mentions, and each member chooses which; see{" "}
          <A href="/docs/team#notifications">Notifications</A>.
        </p>
      </Section>

      <Section id="automate" title="Can we set it up from code or an AI agent?">
        <p>
          Yes. An <A href="/docs/api-tokens">API token</A> works with the{" "}
          <A href="/docs/rest-api">REST API</A>, the <A href="/docs/cli">CLI</A>{" "}
          (<C>showbug init</C> installs the widget in an app’s folder) and the{" "}
          <A href="/docs/mcp">MCP server</A>. Making tokens and creating an
          organisation stay with a signed-in person.
        </p>
      </Section>
    </DocPage>
  );
}
