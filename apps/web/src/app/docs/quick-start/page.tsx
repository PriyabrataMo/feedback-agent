import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Ol, Section } from "../_components/prose";
import { Snippet } from "../_components/snippet";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/quick-start");

const TOC = [
  ["sign-in", "1. Sign in"],
  ["org", "2. Create an organisation"],
  ["project", "3. Create a project"],
  ["origins", "4. Allowed origins"],
  ["snippet", "5. Paste the snippet"],
  ["test", "6. Test it"],
  ["tracker", "7. Connect a tracker"],
] as const;

export default function QuickStartPage() {
  return (
    <DocPage href="/docs/quick-start" toc={TOC}>
      <Section id="sign-in" title="1. Sign in">
        <p>
          Open <A href="/login">Sign in</A> and use your work Google account.
          The first sign-in creates your Showbug account. If a teammate invited
          you, open their invite link instead and sign in with the invited
          address. If you were given a demo account, sign in with its email and
          password in the form on the same page.
        </p>
      </Section>

      <Section id="org" title="2. Create an organisation">
        <p>
          An organisation holds your team, your projects and their sessions.
          After your first sign-in you are asked to name one; you become its
          owner. You can create more later from the organisation switcher.
        </p>
        <p>
          The organisation’s home then shows a four-step checklist: create a
          project, add the snippet, send a test report and connect a tracker.
          Each step ticks itself off as soon as Showbug sees it done, so you can
          follow it instead of this page. Owners and admins see it; hide it with{" "}
          <strong>Hide</strong>.
        </p>
      </Section>

      <Section id="project" title="3. Create a project">
        <p>
          A project is one website or app. Under <strong>Projects</strong>,
          choose <strong>New project</strong>, give it a name and add its
          allowed origins (next step). The project starts with one public key,
          shown on its page.
        </p>
      </Section>

      <Section id="origins" title="4. Allowed origins">
        <p>
          A key only works from the origins you list, one per line. An origin is
          the scheme, host and port, with no path:
        </p>
        <CodeBlock
          code={`https://app.example.com
https://staging.example.com
http://localhost:3000`}
        />
        <p>
          The match is exact: <C>https://example.com</C> does not allow{" "}
          <C>https://www.example.com</C>, and wildcards are not accepted. Add{" "}
          <C>http://localhost:3000</C> (or your dev port) to test locally.
        </p>
      </Section>

      <Section id="snippet" title="5. Paste the snippet">
        <p>
          Copy the snippet from the project’s <strong>Install</strong> section;
          it has your key filled in. Paste it before <C>&lt;/body&gt;</C> on
          every page where people should be able to report a problem:
        </p>
        <Snippet kind="html" />
        <p>
          Using React or Next.js? See <A href="/docs/install">Install</A>.
        </p>
      </Section>

      <Section id="test" title="6. Test it">
        <Ol>
          <li>
            Reload your site. A <strong>Report a problem</strong> button appears
            in the bottom-right corner.
          </li>
          <li>
            Click it, then <strong>Start recording</strong>. Choose{" "}
            <em>this tab</em> in the share dialog and allow the microphone.
          </li>
          <li>
            Describe a problem to the agent for a few seconds, then click Done.
          </li>
          <li>
            Open <strong>Sessions</strong> in the dashboard. The report is there
            with its video, replay and transcript.
          </li>
        </Ol>
        <Callout title="No button?">
          <p>
            Open the browser console and look for a <C>[showbug]</C> message,
            then see <A href="/docs/troubleshooting">Troubleshooting</A>.
          </p>
        </Callout>
      </Section>

      <Section id="tracker" title="7. Connect a tracker">
        <p>
          On the project’s page, open <strong>Integrations</strong> and choose{" "}
          <strong>Add Linear destination</strong> or{" "}
          <strong>Add GitHub destination</strong>. Connect the account in the
          dialog (Connect Linear or an API key; the GitHub App or a token with{" "}
          <em>Issues: Read and write</em>), pick the team or repository, then{" "}
          <strong>Test connection</strong>.
        </p>
        <p>
          The next report becomes an issue there shortly after it ends. A report
          made before you connected reads <strong>No tracker</strong>: open it
          and choose <strong>Send to connected trackers</strong>. See{" "}
          <A href="/docs/integrations">Integrations</A>, and{" "}
          <A href="/docs/troubleshooting#tickets">
            No ticket in Linear or GitHub
          </A>{" "}
          if nothing arrives.
        </p>
        <Callout title="From a terminal">
          <p>
            In your app’s folder, <C>bunx @showbug/cli init</C> signs you in,
            picks or creates the project, allows <C>localhost</C> and adds the
            snippet. See <A href="/docs/cli">CLI</A>.
          </p>
        </Callout>
      </Section>
    </DocPage>
  );
}
