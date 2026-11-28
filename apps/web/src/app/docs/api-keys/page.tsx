import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Ol, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/api-keys");

const TOC = [
  ["public-key", "The public key"],
  ["origins", "Allowed origins"],
  ["rotate", "Rotating a key"],
  ["pause", "Pausing a project"],
  ["delete", "Deleting a project"],
  ["security", "How your data is protected"],
] as const;

export default function ApiKeysPage() {
  return (
    <DocPage href="/docs/api-keys" toc={TOC}>
      <Section id="public-key" title="The public key">
        <p>
          Each project has one or more public keys that look like <C>pk_</C>{" "}
          followed by 24 letters, digits, <C>-</C> or <C>_</C>. A public key is{" "}
          <strong>not a secret</strong>: it sits in your page’s HTML for anyone
          to read. What protects it is the list of allowed origins, checked by
          the Showbug server on every request.
        </p>
        <p>
          The project page lists each key with its label, status, when it was
          created and when it last started a report.
        </p>
      </Section>

      <Section id="origins" title="Allowed origins">
        <p>
          A request is accepted only when the browser’s <C>Origin</C> header is
          on the key’s project list. Origins are compared in one normal form:
        </p>
        <Ul>
          <li>
            <C>http</C> or <C>https</C>, then the host and an optional port. No
            path, query or trailing characters.
          </li>
          <li>
            Case does not matter. The default port is dropped, so{" "}
            <C>https://app.example.com:443</C> is the same as{" "}
            <C>https://app.example.com</C>.
          </li>
          <li>
            No wildcards. List every subdomain you use, including <C>www</C>.
          </li>
          <li>
            Internationalised domain names are stored in their <C>xn--</C> form,
            as browsers send them. The dashboard converts them for you.
          </li>
          <li>Up to 50 origins per project.</li>
        </Ul>
        <Callout tone="warn" title="What an origin check can and cannot do">
          <p>
            It stops other websites from using your key in their visitors’
            browsers. A script outside a browser can fake any origin, so your
            per-project <A href="/docs/limits">limits</A> are what cap the cost
            of a copied key, and revoking the key stops it.
          </p>
        </Callout>
      </Section>

      <Section id="rotate" title="Rotating a key">
        <p>
          A project can hold up to 10 active keys, so you can rotate without
          downtime:
        </p>
        <Ol>
          <li>
            On the project page, create a new key. Give it a label, such as the
            date.
          </li>
          <li>Deploy your site with the new key in the snippet.</li>
          <li>When the old key’s “last used” time stops moving, revoke it.</li>
        </Ol>
        <p>
          A revoked key stops working within 30 seconds and cannot be restored.
          Widgets still using it tell people that reporting is turned off.
        </p>
      </Section>

      <Section id="pause" title="Pausing a project">
        <p>
          <strong>Pause project</strong> stops new reports on every site that
          uses the project’s keys, without changing your site. Sessions already
          recorded stay. <strong>Resume project</strong> turns it back on. Both
          take effect within 30 seconds.
        </p>
        <p>While paused, the widget answers a click on Start with:</p>
        <CodeBlock code="Reporting is turned off on this site right now." />
        <p>
          To stop new reports without pausing, you can also set the hourly or
          monthly limit to 0.
        </p>
      </Section>

      <Section id="delete" title="Deleting a project">
        <p>
          Only an <strong>owner</strong> can delete a project: choose{" "}
          <strong>Delete project</strong> at the bottom of the project page and
          type the project’s slug to confirm. Admins can pause a project but not
          delete it, and an API token can never delete one.
        </p>
        <Ul>
          <li>
            <strong>At once</strong>, the project is hidden. It leaves the
            dashboard, nobody can open its sessions, and its widget stops
            accepting reports on every site that uses its keys (within 30
            seconds, as when a key is revoked).
          </li>
          <li>
            <strong>After 7 days</strong>, it is erased for good: its keys,
            sessions, recordings, replays, integrations and delivery log. The
            organisation’s audit log keeps a record that it was deleted, and by
            whom. Tickets already created in Linear or GitHub, and webhooks
            already sent, stay where they are.
          </li>
        </Ul>
        <Callout title="Changed your mind?">
          <p>
            Contact support within the 7 days and give them the project’s ID (
            <C>prj_…</C>, shown at the top of its page). They can restore it as
            it was, paused or active. After the 7 days nothing can bring it
            back. To stop reports but keep the data, pause the project instead.
          </p>
        </Callout>
      </Section>

      <Section id="security" title="How your data is protected">
        <Ul>
          <li>All traffic uses HTTPS.</li>
          <li>
            Recordings and replays are stored in a private Amazon S3 bucket,
            encrypted at rest, under a separate prefix per organisation.
          </li>
          <li>
            They are served only to signed-in members of the organisation that
            owns the project, through the Showbug API.
          </li>
          <li>
            Upload links are valid for 5 minutes, for one video chunk of the
            session that asked for them. A session cannot upload after its time
            limit.
          </li>
          <li>Dashboard sign-ins last 7 days.</li>
        </Ul>
      </Section>
    </DocPage>
  );
}
