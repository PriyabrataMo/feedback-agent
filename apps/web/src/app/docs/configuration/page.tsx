import { DocPage } from "../_components/doc-page";
import { A, C, Callout, RefTable, Section } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/configuration");

const TOC = [
  ["script", "Script tag attributes"],
  ["react", "React props"],
  ["js", "JavaScript API"],
  ["page", "Attributes on your page"],
  ["project", "Project settings"],
] as const;

export default function ConfigurationPage() {
  return (
    <DocPage href="/docs/configuration" toc={TOC}>
      <p>
        Most settings live in the dashboard, so you can change them without a
        deploy. The snippet itself takes only a key and the API address.
      </p>

      <Section id="script" title="Script tag attributes">
        <RefTable
          head={["Attribute", "Required", "Default", "What it does"]}
          rows={[
            [
              <C key="a">data-key</C>,
              "Yes",
              "None",
              "The project’s public key (pk_…). Without it the loader logs “missing data-key” and shows nothing.",
            ],
            [
              <C key="a">data-api</C>,
              "No",
              "The script’s own origin",
              "Where reports are sent. Keep the value from your project page.",
            ],
            [
              <C key="a">async</C>,
              "No",
              "Not set",
              "Recommended: the script loads without blocking your page.",
            ],
          ]}
        />
        <p>
          The button’s position, colour and text are fixed for now. Custom
          styling is not configurable yet.
        </p>
      </Section>

      <Section id="react" title="React props">
        <p>
          For the copy-paste component on the{" "}
          <A href="/docs/install#react">Install</A> page, the key and API
          address are already in the file; its only prop is <C>user</C>. The
          upcoming <C>@showbug/react</C> package takes these:
        </p>
        <RefTable
          head={["Prop", "Required", "Default", "What it does"]}
          rows={[
            [
              <C key="p">projectKey</C>,
              "Yes",
              "None",
              "The project’s public key.",
            ],
            [
              <C key="p">apiUrl</C>,
              "Yes",
              "None",
              "The API origin from the install snippet (data-api).",
            ],
            [
              <C key="p">scriptUrl</C>,
              "No",
              <C key="d">https://showbugai.com/sdk/loader.js</C>,
              "The loader script. Set it for any other environment.",
            ],
            [
              <C key="p">user</C>,
              "No",
              "None",
              "{ userId, accountId, plan }, all optional strings. Updates are sent to identify().",
            ],
          ]}
        />
        <p>
          Render it once. Unmounting it does not remove the button, and a
          different key needs a page reload.
        </p>
      </Section>

      <Section id="js" title="JavaScript API">
        <RefTable
          head={["Call", "What it does"]}
          rows={[
            [
              <C key="c">window.Showbug.identify(user)</C>,
              "Attaches { userId, accountId, plan } to the next reports. Pass {} to clear it.",
            ],
          ]}
        />
        <p>
          <C>window.Showbug</C> exists once the loader has run. Use optional
          chaining (<C>window.Showbug?.identify(…)</C>) if your code can run
          first.
        </p>
      </Section>

      <Section id="page" title="Attributes on your page">
        <p>
          Put these on your own elements to control what the page replay
          captures. Details and examples are in{" "}
          <A href="/docs/privacy">Privacy and masking</A>.
        </p>
        <RefTable
          head={["Attribute", "Effect"]}
          rows={[
            [
              <C key="a">data-private</C>,
              "The element and its children are left out of the page replay, and clicks on it are not logged.",
            ],
          ]}
        />
        <Callout title="More masking attributes are on the way">
          <p>
            <C>data-showbug-mask</C>, <C>data-showbug-block</C> and{" "}
            <C>data-showbug-unmask</C> are described on the{" "}
            <A href="/docs/privacy#attributes">privacy page</A>.
          </p>
        </Callout>
      </Section>

      <Section id="project" title="Project settings">
        <p>
          Set in the dashboard on the project’s page. Admins and owners can
          change them; changes reach the widget within about 30 seconds.
        </p>
        <RefTable
          head={["Setting", "Default", "Notes"]}
          rows={[
            ["Name", "Set when created", "Up to 120 characters."],
            [
              "Allowed origins",
              "Set when created",
              "Up to 50 origins. See API keys and security.",
            ],
            ["Longest report", "180 seconds", "30 to 600 seconds."],
            ["Reports per hour", "30", "0 to 300. 0 stops new reports."],
            [
              "Reports per month",
              "1,000",
              "0 to 10,000, over a rolling 30 days.",
            ],
            [
              "Reports per visitor IP per hour",
              "10",
              "0 to 60. Saved, but not enforced yet.",
            ],
            ["Status", "Active", "Pause to stop new reports; resume any time."],
            ["Keys", "One key", "Up to 10 active keys per project."],
          ]}
        />
      </Section>
    </DocPage>
  );
}
