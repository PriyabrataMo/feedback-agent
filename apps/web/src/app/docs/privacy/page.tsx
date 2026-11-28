import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/privacy");

const TOC = [
  ["before", "Before a report"],
  ["recorded", "What a report records"],
  ["defaults", "Hidden by default"],
  ["attributes", "Masking attributes"],
  ["video", "The tab video"],
  ["processors", "Who processes the data"],
] as const;

export default function PrivacyPage() {
  return (
    <DocPage href="/docs/privacy" toc={TOC}>
      <Section id="before" title="Before a report">
        <p>
          Until someone clicks <strong>Start</strong> and allows tab sharing and
          the microphone, nothing leaves the page. The loader keeps a short
          rolling buffer in memory so a report can show what happened just
          before it: the last 100 console messages, 100 network requests, 10
          clicks and 30 in-app route changes. It is discarded with the page.
        </p>
        <p>
          The widget’s consent panel tells the user what will be recorded before
          they start.
        </p>
      </Section>

      <Section id="recorded" title="What a report records">
        <RefTable
          head={["Data", "What is kept"]}
          rows={[
            [
              "Tab video",
              "The shared tab only. Sharing a window or the whole screen is refused.",
            ],
            ["Audio", "The user’s microphone and the agent’s voice."],
            ["Page replay", "A DOM recording (rrweb) with the masking below."],
            [
              "Console",
              "Messages, cut to 1,000 characters, with tokens, JWTs, email addresses and password or key values replaced by [REDACTED].",
            ],
            [
              "Network",
              "For fetch and XHR: method, address without query string, status and timing. Never headers or bodies.",
            ],
            [
              "Clicks",
              "A CSS selector and up to 60 characters of a button or link’s text.",
            ],
            [
              "Page address",
              "Origin and path only. Query strings are dropped.",
            ],
            ["Transcript", "What the user and the agent said, as text."],
            ["Browser", "The user agent string."],
            [
              "User",
              "Only what you pass to identify(): userId, accountId, plan.",
            ],
          ]}
        />
      </Section>

      <Section id="defaults" title="Hidden by default">
        <Ul>
          <li>
            <strong>Every form field’s value</strong> is masked in the page
            replay. Typed text shows as <C>*</C> characters.
          </li>
          <li>
            <strong>Password, card and one-time-code fields</strong> are hidden
            completely, even their length. A field counts as sensitive when its{" "}
            <C>type</C> is <C>password</C>, its <C>autocomplete</C> is{" "}
            <C>cc-number</C>, <C>cc-csc</C>, <C>cc-exp</C>,{" "}
            <C>current-password</C>, <C>new-password</C> or <C>one-time-code</C>
            , or its name or id looks like card, cvv, cvc, iban, ssn or pan.
          </li>
          <li>
            <strong>Card numbers</strong> (13 to 19 digits that pass the Luhn
            check) are replaced with <C>[REDACTED]</C> wherever they appear in
            the replay text.
          </li>
          <li>
            In the dashboard, hidden fields are drawn as a{" "}
            <strong>Hidden for privacy</strong> placeholder.
          </li>
        </Ul>
        <Callout tone="soon" title="Being finalised">
          <p>
            Sensitive-field detection, card-number redaction and the dashboard
            placeholder are being rolled out now. Until this note is removed,
            treat the first point (all form values masked in the replay) as the
            guarantee, and mark sensitive areas yourself with the attributes
            below.
          </p>
        </Callout>
      </Section>

      <Section id="attributes" title="Masking attributes">
        <p>
          Add these to your own HTML. They apply to the element and everything
          inside it.
        </p>
        <RefTable
          head={["Attribute", "Effect in the replay"]}
          rows={[
            [
              <C key="a">data-showbug-mask</C>,
              "Text is masked. Layout stays, so you can still see where things are.",
            ],
            [
              <C key="a">data-showbug-block</C>,
              "The element is replaced by an empty box of the same size. Clicks on it are not logged.",
            ],
            [
              <C key="a">data-showbug-unmask</C>,
              "On a form field: its value is recorded as typed. Card numbers are still redacted, and password, card and one-time-code fields stay hidden.",
            ],
            [
              <C key="a">data-private</C>,
              "The original name for data-showbug-block. It keeps working.",
            ],
          ]}
        />
        <CodeBlock
          code={`<!-- Hide a customer's address but keep the layout -->
<div data-showbug-mask>12 Example Street, Pune</div>

<!-- Replace a whole panel with a placeholder box -->
<section data-showbug-block>…billing details…</section>

<!-- A harmless field you want to see in replays -->
<input name="search" data-showbug-unmask />`}
        />
      </Section>

      <Section id="video" title="The tab video">
        <p>
          The video is a real recording of the shared tab’s pixels, so page
          attributes cannot change what was on screen after the fact.
        </p>
        <Callout tone="warn" title="Today: the video shows what the user sees">
          <p>
            The masking above applies to the page replay, not to the video.
            Covering sensitive fields in the video before it is uploaded is
            being built. Until then, do not load the widget on pages that show
            data that must never be recorded, such as a card entry form.
          </p>
        </Callout>
      </Section>

      <Section id="processors" title="Who processes the data">
        <Ul>
          <li>
            <strong>Showbug</strong> stores recordings and replays in Amazon S3
            in the Mumbai region (ap-south-1). See the{" "}
            <A href="/docs/faq">FAQ</A> for retention.
          </li>
          <li>
            <strong>OpenAI</strong> runs the voice agent. During a report it
            receives the user’s voice and a reduced screenshot of the tab (768
            pixels wide) at most every 4 seconds, when the screen changes. After
            the report, the transcript, console errors, failed requests, clicks
            and page address are sent to it to write the summary.
          </li>
          <li>
            <strong>Your tracker</strong> (Linear or your webhook) receives the
            ticket: summary, steps, page address, identified user, browser, a
            transcript excerpt, console errors, failed requests, the last clicks
            and a link to the session. The link needs a dashboard sign-in.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
