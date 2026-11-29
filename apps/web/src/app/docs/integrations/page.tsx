import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Ol, RefTable, Section, Ul } from "../_components/prose";
import { OriginCode } from "../_components/with-origins";
import type { Origins } from "../_lib/origins";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/integrations");

const TOC = [
  ["connect", "Connecting"],
  ["log", "The delivery log"],
  ["webhooks", "Webhooks"],
  ["payload", "Events and payload"],
  ["verify", "Verifying the signature"],
  ["retries", "Retries and limits"],
  ["slack", "Slack"],
  ["email", "Email notifications"],
] as const;

const PAYLOAD = ({ web }: Origins) =>
  `{
  "id": "evt_0123456789abcdef",
  "type": "session.completed",
  "created_at": "2026-11-28T10:00:00.000Z",
  "data": {
    "session_id": "ses_…",
    "project_id": "prj_…",
    "org_id": "org_…",
    "session": {
      "url": "https://app.example.com/settings/billing",
      "started_at": "2026-11-28T09:58:00.000Z",
      "ended_at": "2026-11-28T10:00:00.000Z",
      "recording_url": "${web}/dashboard/org_…/sessions/ses_…"
    },
    "report": {
      "title": "Save button does nothing on the billing page",
      "summary": "The user changed the billing email and clicked Save…",
      "expected": "A confirmation that the email was saved",
      "actual": "Nothing happens; a 500 appears in the network log",
      "repro_steps": ["Open /settings/billing", "Change the email", "Click Save"],
      "severity": "high",
      "area": "billing",
      "frequency": "always",
      "confidence": "medium",
      "missing_info": [],
      "body_markdown": "## Summary\\n…"
    }
  }
}`;

const VERIFY_NODE = `import crypto from "node:crypto";

// rawBody: the exact bytes received (not re-serialised JSON).
export function verifyShowbug(rawBody, header, secret) {
  const parts = header.split(",").map((part) => part.split("="));
  const t = parts.find(([key]) => key === "t")?.[1];
  if (!t || Math.abs(Date.now() / 1000 - Number(t)) > 300) return false;

  const expected = crypto
    .createHmac("sha256", secret)
    .update(\`\${t}.\`)
    .update(rawBody)
    .digest("hex");
  // After a secret rotation the header carries two v1 values: either may match.
  return parts.some(
    ([key, value]) =>
      key === "v1" &&
      value.length === expected.length &&
      crypto.timingSafeEqual(Buffer.from(value), Buffer.from(expected)),
  );
}`;

const VERIFY_PY = `import hashlib, hmac, time

def verify_showbug(raw_body: bytes, header: str, secret: str) -> bool:
    parts = [p.split("=", 1) for p in header.split(",")]
    t = next((v for k, v in parts if k == "t"), "")
    if not t.isdigit() or abs(time.time() - int(t)) > 300:
        return False
    mac = hmac.new(secret.encode(), t.encode() + b"." + raw_body, hashlib.sha256)
    # After a secret rotation the header carries two v1 values: either may match.
    return any(k == "v1" and hmac.compare_digest(v, mac.hexdigest()) for k, v in parts)`;

export default function IntegrationsPage() {
  return (
    <DocPage href="/docs/integrations" toc={TOC}>
      <Section id="connect" title="Connecting">
        <p>
          There are two levels. A <strong>connection</strong> belongs to your
          organisation: one Linear workspace or one GitHub account, connected
          once under <C>Settings</C> → <C>Integrations</C>. A{" "}
          <strong>destination</strong> belongs to a project: it sends through a
          connection and chooses only the team or repository and the labels. On
          a project’s <C>Integrations</C> page, adding a destination means
          picking a connection your organisation already has or connecting a new
          one right there. A project can have up to 10 destinations. Owners and
          admins can connect and change them; everyone else can see them and the
          delivery log. Credentials are encrypted and never shown again.
        </p>
        <RefTable
          head={["Destination", "How to connect", "What it does"]}
          rows={[
            [
              "Linear",
              "Connect Linear (OAuth), where the server offers it, or paste a personal API key from Linear → Settings → Security & access.",
              "Creates an issue for every finished report, in the team you pick.",
            ],
            [
              "GitHub Issues",
              "Install the GitHub App, where the server offers it, or paste a fine-grained token with Issues: read and write on the repositories you want reports in.",
              "Opens an issue in the repository you pick, with your labels.",
            ],
            [
              "Slack",
              "Paste a Slack incoming webhook URL for the channel. Slack destinations belong to one project and use no connection.",
              "Posts each finished report to the channel, or only the high and critical ones.",
            ],
            [
              "Webhook",
              "Enter an https endpoint and choose the events. The signing secret is shown once. Webhooks belong to one project and use no connection.",
              "Sends each event as signed JSON to your own system.",
            ],
          ]}
        />
        <p>
          Each connect dialog links to the page where the key or token is made.
          Use <C>Test connection</C> (a connection or a destination),{" "}
          <C>Send test event</C> (webhook) or <C>Send test message</C> (Slack)
          to check one. The answer stays on the card (<C>Last test passed</C> or
          why it failed), and a test also shows as a row in the delivery log
          marked <C>Test</C>.
        </p>
        <p>
          A destination can be paused and resumed while you fix something. A
          paused destination <em>holds</em> reports and sends them when you
          resume. Removing a destination cancels its pending deliveries and
          leaves the connection for your other projects. Issues already created
          stay where they are.
        </p>
        <p>
          <C>Disconnect</C> on a connection removes it and every project’s
          destination that sends through it, and cancels what they had queued;
          Showbug asks Linear to revoke an OAuth grant, while a key or a token
          is only forgotten here, so revoke it at the provider too. If a
          provider refuses a connection’s credentials (a revoked key, an
          uninstalled App), the connection reads <C>Needs reconnecting</C>, the
          destinations sending through it read <C>Reconnect</C>, and nothing is
          sent until it is connected again.
        </p>
      </Section>

      <Section id="log" title="The delivery log">
        <p>
          Every report that finishes makes one delivery per destination. The
          project’s Integrations page lists them, newest first, with the
          report’s title linking to the session.
        </p>
        <RefTable
          head={["Status", "Meaning"]}
          rows={[
            [
              <C key="s">Pending</C>,
              "Waiting for its first try, or for the next one after a failure.",
            ],
            [<C key="s">Sending</C>, "A worker has it right now."],
            [
              <C key="s">Delivered</C>,
              "The tracker or your endpoint accepted it.",
            ],
            [
              <C key="s">Failed</C>,
              "Out of tries, or refused for good. Admins can retry it.",
            ],
            [
              <C key="s">Cancelled</C>,
              "The destination was removed first, or the report was below a Slack channel’s minimum severity.",
            ],
          ]}
        />
        <Ul>
          <li>
            <strong>1 of 12 tries</strong> counts the sends so far against the
            most a delivery gets.
          </li>
          <li>
            Expand a row for its ids, the HTTP status, how long it took and the
            raw error. A destination only shows a red <C>Last error</C> while no
            delivery has succeeded since.
          </li>
          <li>
            Filter by status. A session’s own page lists its deliveries under
            the Ticket section.
          </li>
        </Ul>
      </Section>

      <Section id="webhooks" title="Webhooks">
        <p>
          Showbug sends a <C>POST</C> with a JSON body to your endpoint for each
          event you chose. Answer with any 2xx within 10 seconds. These headers
          come with it:
        </p>
        <RefTable
          head={["Header", "Value"]}
          rows={[
            [<C key="h">Content-Type</C>, <C key="v">application/json</C>],
            [
              <C key="h">Showbug-Event-Id</C>,
              "The same on every retry of one event. Use it to ignore duplicates.",
            ],
            [
              <C key="h">Showbug-Signature</C>,
              <span key="v">
                <C>t=&lt;unix&gt;,v1=&lt;hex&gt;</C>: the hex HMAC-SHA256 of{" "}
                <C>{"{t}.{raw body}"}</C> with your <C>whsec_…</C> secret.
              </span>,
            ],
          ]}
        />
        <p>
          <C>Rotate secret</C> makes a new one. For 24 hours each delivery
          carries two <C>v1=</C> values, so you can switch your receiver over
          without dropping events.
        </p>
      </Section>

      <Section id="payload" title="Events and payload">
        <RefTable
          head={["Event", "Sent when", "data"]}
          rows={[
            [
              <C key="e">session.completed</C>,
              "a session ends",
              "session_id, project_id, org_id, session (url, started_at, ended_at, recording_url) and report (title, summary, expected, actual, repro_steps, severity…)",
            ],
            [
              <C key="e">ticket.created</C>,
              "a Linear or GitHub issue was made for the session",
              "ticket (provider, external_id, url)",
            ],
            [
              <C key="e">ping</C>,
              "you press Send test event",
              "destination_id and a short message",
            ],
          ]}
        />
        <OriginCode code={PAYLOAD} />
        <RefTable
          head={["Field", "Values"]}
          rows={[
            [<C key="f">severity</C>, "low, medium, high, critical"],
            [<C key="f">frequency</C>, "always, sometimes, once, unknown"],
            [
              <C key="f">confidence</C>,
              "low, medium, high: could a developer act on it without asking the user?",
            ],
            [
              <C key="f">body_markdown</C>,
              "The full ticket text, ready to paste into any tracker.",
            ],
          ]}
        />
        <p>
          Every field is <C>snake_case</C> and every <C>created_at</C> is UTC
          ISO-8601 with milliseconds and a <C>Z</C>. <C>ticket.created</C> is
          sent once for each tracker that made an issue, so a project with both
          Linear and GitHub gets two for a session. New fields may be added;
          ignore ones you do not know.
        </p>
      </Section>

      <Section id="verify" title="Verifying the signature">
        <Ol>
          <li>Take the raw request body, not re-serialised JSON.</li>
          <li>
            Compute the HMAC-SHA256 of <C>{"{t}.{raw body}"}</C> with your
            secret and compare it, in constant time, with each <C>v1=</C> value.
          </li>
          <li>
            Reject the request if <C>t</C> is more than 5 minutes old.
          </li>
        </Ol>
        <p className="font-semibold">Node.js</p>
        <CodeBlock code={VERIFY_NODE} />
        <p className="font-semibold">Python</p>
        <CodeBlock code={VERIFY_PY} />
      </Section>

      <Section id="retries" title="Retries and limits">
        <Ul>
          <li>
            A timeout, a network error, 408, 425, 429 or a 5xx is retried, up to
            12 times, with a growing wait (between 30 seconds and up to 6 hours;{" "}
            <C>Retry-After</C> is respected), and so is a GitHub rate limit.
            Refused credentials, and a GitHub 403, 404 or 422 that is not a rate
            limit, fail at once with what to fix. Any other 4xx, or a redirect,
            is permanent and stops after 3 tries.
          </li>
          <li>
            After 5 failures in a row a destination backs off for a while (1
            minute, doubling, up to 1 hour) and its queued deliveries wait.
            Other projects are not held up.
          </li>
          <li>
            A webhook URL must be https, and its host must resolve only to
            public addresses. Redirects are not followed.
          </li>
          <li>
            Rate limits per destination, per minute: Linear 60, GitHub 30, Slack
            60, webhook 120.
          </li>
        </Ul>
        <Callout title="Sent by hand">
          <p>
            Failed deliveries can be retried from the delivery log, or all of a
            session’s at once with <C>Retry ticket</C> on its page. A report
            that ended before anything was connected has{" "}
            <C>Send to connected trackers</C>, which sends it to each
            destination that has not had it, once. See{" "}
            <A href="/docs/tickets">Tickets</A> for what a ticket contains.
          </p>
        </Callout>
      </Section>

      <Section id="slack" title="Slack">
        <p>
          A Slack destination posts a project’s finished reports to one channel
          through a Slack incoming webhook. Owners and admins add it on the
          project’s <C>Integrations</C> page.
        </p>
        <Ol>
          <li>
            In Slack, create an app for your workspace (or open one you have),
            turn on <strong>Incoming Webhooks</strong> and choose{" "}
            <strong>Add New Webhook to Workspace</strong> for the channel. Copy
            the URL, which starts with <C>https://hooks.slack.com/services/</C>.
          </li>
          <li>
            On the project’s <C>Integrations</C> page, choose <C>Add Slack</C>,
            paste the URL as <C>Webhook URL</C> and pick <C>Every report</C> or{" "}
            <C>Only high and critical reports</C>.
          </li>
          <li>
            Choose <C>Send test message</C>. The channel gets “Showbug is
            connected to this channel.”
          </li>
        </Ol>
        <p>
          Each message has a colour bar for the severity, the title linked to
          the session, the first lines of the summary, the area, project, page
          and reporter, what was expected and what happened, and an{" "}
          <C>Open in Showbug</C> button (with <C>Open ticket</C> too, when the
          Linear or GitHub issue already exists). What users said is posted as
          plain text, so it cannot mention anyone or add a link.
        </p>
        <Ul>
          <li>
            The URL is the credential: anyone who has it can post to the
            channel. Showbug encrypts it and never shows it again. To move to
            another channel, or after Slack revokes the URL, paste a new one
            under <C>Replace the webhook URL</C> on the destination’s card.
          </li>
          <li>
            Only Slack’s own hosts are accepted: <C>hooks.slack.com</C> and{" "}
            <C>hooks.slack-gov.com</C>, over https, with no query string.
          </li>
          <li>
            A report below the channel’s minimum is not posted. Its row in the
            delivery log reads <C>Cancelled</C>, with “Not posted: below this
            channel’s minimum severity.”
          </li>
          <li>
            Slack posts are retried, paused and logged like any other delivery.
            See <A href="/docs/troubleshooting#slack">Troubleshooting</A> when
            nothing arrives.
          </li>
        </Ul>
      </Section>

      <Section id="email" title="Email notifications">
        <p>
          Showbug can also email people about new reports, about a destination
          that stopped delivering, and about mentions in comments. Each member
          chooses their own under <C>Settings</C> → <C>Notifications</C>. See{" "}
          <A href="/docs/team#notifications">Notifications</A>.
        </p>
      </Section>
    </DocPage>
  );
}
