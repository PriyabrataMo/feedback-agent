import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, ComingSoon, Section, Ul } from "../_components/prose";
import { Snippet } from "../_components/snippet";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/install");

const TOC = [
  ["html", "Plain HTML"],
  ["react", "React"],
  ["nextjs", "Next.js (App Router)"],
  ["identify", "Identify your users"],
  ["csp", "Content Security Policy"],
  ["behaviour", "How the widget behaves"],
] as const;

export default function InstallPage() {
  return (
    <DocPage href="/docs/install" toc={TOC}>
      <Callout title="Use the snippet from your project page">
        <p>
          The examples below have a placeholder key. The project page in the
          dashboard shows the same code with your real key and the right API
          address for your workspace.
        </p>
      </Callout>

      <Section id="html" title="Plain HTML">
        <p>
          Add the script before <C>&lt;/body&gt;</C> on every page that should
          show the button. It loads asynchronously and does not block your page.
        </p>
        <Snippet kind="html" />
      </Section>

      <Section id="react" title="React">
        <p>
          Copy this component into your app and render it once, near the root.
          It adds the script a single time and keeps the signed-in user in sync.
          It has no dependencies.
        </p>
        <Snippet kind="react" />
        <CodeBlock
          code={`<Showbug user={{ userId: currentUser.id, accountId: currentUser.orgId }} />`}
        />
        <p>
          An npm package, <C>@showbug/react</C>, with the same component is
          <ComingSoon />. Until it is published, copy the component above.
        </p>
      </Section>

      <Section id="nextjs" title="Next.js (App Router)">
        <p>
          Load the script from the root layout with <C>next/script</C>, so it is
          on every route:
        </p>
        <Snippet kind="next" />
        <p>
          To identify the signed-in user, call <C>window.Showbug?.identify()</C>{" "}
          from a client component, or use the React component above in a{" "}
          <C>&quot;use client&quot;</C> file instead of the <C>Script</C> tag.
        </p>
      </Section>

      <Section id="identify" title="Identify your users">
        <p>
          Tell Showbug who is signed in and each report carries it. Call this
          after the script has loaded, and again when the user changes. All
          three fields are optional strings.
        </p>
        <CodeBlock
          code={`window.Showbug?.identify({
  userId: "u_123",     // your id for the person
  accountId: "acme",   // the customer account they belong to
  plan: "pro",
});`}
        />
        <Ul>
          <li>Values are cut to 200 characters. Other fields are dropped.</li>
          <li>
            Send ids, not names or email addresses, unless you want them stored
            with the report.
          </li>
          <li>
            On sign-out, call <C>identify({"{}"})</C> to clear the user.
          </li>
        </Ul>
      </Section>

      <Section id="csp" title="Content Security Policy">
        <p>
          Sites without a Content Security Policy need no change. If yours sends
          one, allow these sources:
        </p>
        <Snippet kind="csp" />
        <Ul>
          <li>
            <C>script-src</C>: the loader, and <C>session.js</C>, which the
            loader imports from the same place when a report starts.
          </li>
          <li>
            <C>connect-src</C>: the Showbug API, which also relays the voice
            agent’s call, and the storage bucket that receives the recording.
          </li>
          <li>
            <C>style-src &apos;unsafe-inline&apos;</C>: the widget styles itself
            inside its own shadow root.
          </li>
          <li>
            A <C>Permissions-Policy</C> header must not deny{" "}
            <C>display-capture</C> or <C>microphone</C>.
          </li>
        </Ul>
        <Callout tone="warn" title="Test the policy first">
          <p>
            This list is derived from what the widget does, not tested against
            every policy. Ship it as <C>Content-Security-Policy-Report-Only</C>{" "}
            first and watch for violations.
          </p>
        </Callout>
      </Section>

      <Section id="behaviour" title="How the widget behaves">
        <Ul>
          <li>
            The button lives outside your app, in a closed shadow root at the
            bottom-right. Your CSS does not affect it and it survives
            client-side navigation.
          </li>
          <li>
            The loader is about 7 KB compressed. The recorder (about 90 KB
            compressed) downloads only when someone clicks Start recording.
          </li>
          <li>
            In-app route changes are recorded as part of the report. A full page
            load ends the report; what was recorded until then is kept.
          </li>
          <li>
            Load the script once per page. A second copy adds a second button.
          </li>
        </Ul>
        <p>
          Next: <A href="/docs/configuration">Configuration</A> lists every
          attribute and prop.
        </p>
      </Section>
    </DocPage>
  );
}
