import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import {
  C,
  Callout,
  ComingSoon,
  Ol,
  RefTable,
  Section,
  Ul,
} from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/tickets");

const TOC = [
  ["how", "How a ticket is made"],
  ["connect", "Connecting a tracker"],
  ["linear", "Linear"],
  ["webhook", "Webhooks"],
  ["payload", "Webhook payload"],
  ["verify", "Verifying the signature"],
  ["retries", "Retries and failures"],
] as const;

const PAYLOAD = `{
  "event": "ticket.requested",
  "version": 1,
  "ticket": {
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
    "labels": [],
    "page_url": "https://app.example.com/settings/billing",
    "recording_url": "https://showbugai.com/dashboard/org_…/sessions/ses_…",
    "body_markdown": "## Summary\\n…",
    "source": "llm",
    "project_id": "prj_…",
    "session_id": "ses_…",
    "idempotency_key": "prj_…:ses_…"
  }
}`;

const VERIFY_NODE = `import crypto from "node:crypto";

// rawBody: the exact bytes received (not re-serialised JSON).
export function verifyShowbug(rawBody, headers, secret) {
  const timestamp = headers["x-feedback-timestamp"];
  const signature = headers["x-feedback-signature"] ?? "";
  if (Math.abs(Date.now() / 1000 - Number(timestamp)) > 300) return false;

  const expected =
    "sha256=" +
    crypto.createHmac("sha256", secret).update(\`\${timestamp}.\`).update(rawBody).digest("hex");
  const a = Buffer.from(signature);
  const b = Buffer.from(expected);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}`;

const VERIFY_PY = `import hashlib, hmac, time

def verify_showbug(raw_body: bytes, headers, secret: str) -> bool:
    timestamp = headers.get("X-Feedback-Timestamp", "")
    signature = headers.get("X-Feedback-Signature", "")
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > 300:
        return False
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256)
    return hmac.compare_digest(signature, "sha256=" + mac.hexdigest())`;

export default function TicketsPage() {
  return (
    <DocPage href="/docs/tickets" toc={TOC}>
      <Section id="how" title="How a ticket is made">
        <Ol>
          <li>The user clicks Done (or the session ends another way).</li>
          <li>
            Showbug writes a title, summary, expected and actual behaviour,
            steps to reproduce, a severity, an area and a frequency from the
            transcript and diagnostics.
          </li>
          <li>
            The ticket is created in your tracker with that text, the page, the
            identified user, the browser, a transcript excerpt, console errors,
            failed requests, the last clicks and a link to the session.
          </li>
          <li>
            The ticket link appears on the session’s page in the dashboard.
          </li>
        </Ol>
        <p>
          The steps are derived from the conversation and the page activity.
          Check them against the recording before acting on them.
        </p>
      </Section>

      <Section id="connect" title="Connecting a tracker">
        <p>
          Today one tracker is connected for the whole Showbug workspace, by the
          Showbug team. Every project’s reports go to it. To connect yours, send
          your Showbug contact either your Linear team, or your webhook URL.
        </p>
        <p>
          Per-project connections, set up by your admins in the dashboard, are
          <ComingSoon />.
        </p>
        <Callout title="No tracker yet?">
          <p>
            Reports are still recorded and summarised. Their ticket status is{" "}
            <C>skipped</C> and you work from the dashboard.
          </p>
        </Callout>
      </Section>

      <Section id="linear" title="Linear">
        <Ul>
          <li>
            Each report becomes an issue in one Linear team, with the title and
            the full Markdown description.
          </li>
          <li>
            Severity sets the priority: critical → Urgent, high → High, medium →
            Medium, low → Low.
          </li>
          <li>Optional labels can be added to every issue.</li>
        </Ul>
      </Section>

      <Section id="webhook" title="Webhooks">
        <p>
          Showbug sends a <C>POST</C> with a JSON body to your HTTPS endpoint
          for each report, with these headers:
        </p>
        <RefTable
          head={["Header", "Value"]}
          rows={[
            [<C key="h">Content-Type</C>, <C key="v">application/json</C>],
            [
              <C key="h">X-Feedback-Timestamp</C>,
              "Unix time in seconds when the request was signed.",
            ],
            [
              <C key="h">X-Feedback-Signature</C>,
              <span key="v">
                <C>sha256=</C> + hex HMAC-SHA256 of{" "}
                <C>{"{timestamp}.{raw body}"}</C> with your shared secret.
              </span>,
            ],
            [
              <C key="h">X-Feedback-Idempotency-Key</C>,
              "The same for every delivery of one report. Use it to ignore duplicates.",
            ],
          ]}
        />
        <p>
          Answer with any 2xx status. To show a link to your ticket in the
          dashboard, answer with JSON such as{" "}
          <C>
            {'{"id": "BUG-42", "url": "https://tracker.example.com/BUG-42"}'}
          </C>
          .
        </p>
      </Section>

      <Section id="payload" title="Webhook payload">
        <CodeBlock code={PAYLOAD} />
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
              <C key="f">source</C>,
              "llm, or fallback when the summary was built without the language model",
            ],
            [
              <C key="f">body_markdown</C>,
              "The full ticket text, ready to paste into any tracker.",
            ],
          ]}
        />
        <p>
          Keys are sorted alphabetically in the real body. New fields may be
          added; ignore ones you do not know.
        </p>
      </Section>

      <Section id="verify" title="Verifying the signature">
        <p>
          Verify every request before trusting it. Use the raw request body,
          reject timestamps older than five minutes, and compare in constant
          time.
        </p>
        <p className="font-semibold">Node.js</p>
        <CodeBlock code={VERIFY_NODE} />
        <p className="font-semibold">Python</p>
        <CodeBlock code={VERIFY_PY} />
      </Section>

      <Section id="retries" title="Retries and failures">
        <Ul>
          <li>
            Each delivery is tried up to 3 times, with backoff, on network
            errors, timeouts, 408, 425, 429 and 5xx. A <C>Retry-After</C> header
            is respected. Each attempt is signed again with a fresh timestamp.
          </li>
          <li>Other 4xx answers fail at once.</li>
          <li>
            A failed ticket shows its reason on the session page. Admins and
            owners can retry it there; the same idempotency key is used.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
