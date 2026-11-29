import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, H3, RefTable, Section, Ul } from "../_components/prose";
import { API_ORIGIN, WEB_ORIGIN } from "../_lib/origins";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/privacy");

const TOC = [
  ["before", "Before a report"],
  ["recorded", "What a report records"],
  ["defaults", "Hidden by default"],
  ["not-hidden", "What is not hidden"],
  ["attributes", "Masking attributes"],
  ["video", "The tab video"],
  ["processors", "Who processes the data"],
] as const;

export default function PrivacyPage() {
  return (
    <DocPage href="/docs/privacy" toc={TOC}>
      <Section id="before" title="Before a report">
        <p>
          Until someone clicks <strong>Start recording</strong> and allows tab
          sharing and the microphone, nothing leaves the page. The loader keeps
          a short rolling buffer in memory so a report can show what happened
          just before it: the last 100 console messages, 100 network requests,
          10 clicks and 30 in-app route changes. It is discarded with the page.
        </p>
        <p>
          The widget’s consent panel tells the user what will be recorded, and
          what is and is not hidden, before they start.
        </p>
      </Section>

      <Section id="recorded" title="What a report records">
        <RefTable
          head={["Data", "What is kept"]}
          rows={[
            [
              "Tab video",
              "The shared tab only. Sharing a window or the whole screen is refused. Form fields and editors are covered with boxes before the video is recorded (see below).",
            ],
            [
              "Audio",
              "The user’s microphone and the agent’s voice, as spoken. Audio is not masked.",
            ],
            ["Page replay", "A DOM recording (rrweb) with the masking below."],
            [
              "Console",
              "Messages, cut to 1,000 characters, with tokens, JWTs, email addresses and password or key values replaced by [REDACTED]. This is pattern matching, so treat it as best effort.",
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
            [
              "Transcript",
              "What the user and the agent said, as text, with card numbers removed.",
            ],
            ["Browser", "The user agent string."],
            [
              "User",
              "Only what you pass to identify(): userId, accountId, plan. Your page supplies it and Showbug does not verify it.",
            ],
          ]}
        />
      </Section>

      <Section id="defaults" title="Hidden by default">
        <H3>In the page replay</H3>
        <Ul>
          <li>
            <strong>Form field values.</strong> Typed text in every text-like
            field (text, email, number, search, date, text area, the choice in a
            dropdown, a chosen file’s name) shows as <C>*</C> characters, one
            per character. The state of checkboxes and radio buttons is
            recorded.
          </li>
          <li>
            <strong>
              Password, card and one-time-code fields, and hidden inputs,
            </strong>{" "}
            are replaced by <C>********</C>, so even their length is hidden. A
            field counts as sensitive when its <C>type</C> is <C>password</C> or{" "}
            <C>hidden</C>, its <C>autocomplete</C> is <C>cc-number</C>,{" "}
            <C>cc-csc</C>, <C>cc-exp</C>, <C>current-password</C>,{" "}
            <C>new-password</C> or <C>one-time-code</C>, or its name or id looks
            like card, cvv, cvc, iban, ssn or pan.
          </li>
          <li>
            <strong>Editors.</strong> Text inside a <C>contenteditable</C>{" "}
            element, such as a rich-text editor, is masked like a field, and
            clicks inside it are not logged.
          </li>
          <li>
            <strong>Card numbers</strong> (13 to 19 digits that pass the Luhn
            check) are replaced with <C>[REDACTED]</C> in page text and in the{" "}
            <C>value</C>, <C>placeholder</C>, <C>title</C>, <C>alt</C> and{" "}
            <C>aria-label</C> attributes.
          </li>
          <li>
            <strong>Anti-forgery tokens.</strong> The content of{" "}
            <C>&lt;meta&gt;</C> tags whose name contains csrf, xsrf, token,
            nonce or secret is dropped.
          </li>
          <li>
            In the dashboard, hidden fields are drawn as a{" "}
            <strong>Hidden for privacy</strong> placeholder.
          </li>
        </Ul>
        <H3>In the tab video</H3>
        <p>
          These regions are painted over with solid boxes before a frame is
          recorded or sent to the voice agent:
        </p>
        <Ul>
          <li>
            <strong>Every text-like field,</strong> whatever its name: text,
            email, number, search, date, file, text area and dropdown. A
            one-time code, a PIN, an API key, or a password box switched to
            plain text by a “show” button is covered without any naming rule.
            Password, card and one-time-code fields stay covered even with{" "}
            <C>data-showbug-unmask</C>.
          </li>
          <li>
            <strong>Editors:</strong> <C>contenteditable</C> elements, and
            iframes in design mode.
          </li>
          <li>
            <strong>Marked elements:</strong> anything with{" "}
            <C>data-showbug-mask</C>, <C>data-showbug-block</C> or{" "}
            <C>data-private</C>.
          </li>
          <li>
            <strong>Card numbers</strong> written in page text, and any field
            that holds one, even an unmasked field.
          </li>
          <li>
            <strong>Frames and shadow DOM.</strong> Fields inside open shadow
            roots and same-origin iframes are covered too. An iframe from
            another origin, or a sandboxed one, cannot be inspected, so it is
            covered whole unless it carries <C>data-showbug-unmask</C>. A
            same-origin iframe that is scaled or rotated with CSS is always
            covered whole, because boxes cannot be placed inside it reliably.
          </li>
        </Ul>
        <p>
          Checkboxes, radio buttons, buttons, sliders and colour pickers are not
          covered: nothing typed is in them. A field or frame added while a
          report is running is covered within about a second.
        </p>
      </Section>

      <Section id="not-hidden" title="What is not hidden">
        <p>Say these plainly to your own users:</p>
        <Ul>
          <li>
            <strong>Page text.</strong> Names, balances, ticket contents and
            anything else the page prints are in the video and the replay as the
            user saw them, including text your app builds from what someone
            typed. Hide it with <C>data-showbug-mask</C> or{" "}
            <C>data-showbug-block</C>, or turn on <C>data-mask-all-text</C>.
          </li>
          <li>
            <strong>Most attributes.</strong> Link addresses (with their query
            strings), image, script and stylesheet addresses, <C>data-*</C>{" "}
            attributes, ids and class names are recorded as they are. Only the
            attributes listed above are masked. A dropdown’s list of options is
            page text.
          </li>
          <li>
            <strong>Anything drawn instead of written:</strong> text inside
            images, canvas or video, and plug-in content, unless it sits inside
            a covered region.
          </li>
          <li>
            <strong>Closed shadow roots.</strong> Fields and text inside them
            cannot be found. Put <C>data-showbug-block</C> on the element that
            hosts one.
          </li>
          <li>
            <strong>A card number split over several elements</strong> is not
            recognised as one number in page text. Fields are covered whatever
            they hold.
          </li>
          <li>
            <strong>Audio.</strong> The voice agent is told to interrupt anyone
            who starts reading out a card number, password or code, but the
            audio itself is not edited: what is said stays in the recording and
            goes to the voice provider. Card numbers are removed from the
            written transcript only.
          </li>
          <li>
            <strong>The user you identify.</strong> Values passed to{" "}
            <C>identify()</C> come from your page and are not verified; anyone
            who can run script on the page can set them. Treat them as a claim.
          </li>
          <li>
            <strong>Masking happens in the browser.</strong> It runs in the
            visitor’s browser before anything is uploaded. The server removes
            card numbers from transcripts, console messages and click text, and
            strips query strings from addresses, a second time, but it cannot
            mask replay events or video after the fact.
          </li>
        </Ul>
      </Section>

      <Section id="attributes" title="Masking attributes">
        <p>
          Add these to your own HTML. Those on an element apply to the element
          and everything inside it.
        </p>
        <RefTable
          head={["Attribute", "Put it on", "Effect"]}
          rows={[
            [
              <C key="a">data-showbug-mask</C>,
              "Any element",
              "Replay: text is masked, and the layout stays so you can still see where things are. Video: the element is covered. Clicks inside it are not logged.",
            ],
            [
              <C key="a">data-showbug-block</C>,
              "Any element",
              "Replay: replaced by an empty box of the same size. Video: covered. Clicks inside it are not logged.",
            ],
            [
              <C key="a">data-showbug-unmask</C>,
              "A form field, an editor or an iframe",
              "A field or editor is recorded as typed and left uncovered. Card numbers are still hidden, and password, card, one-time-code and hidden fields stay hidden. On an iframe, its content is left uncovered in the video.",
            ],
            [
              <C key="a">data-private</C>,
              "Any element",
              "The original name for data-showbug-block. It keeps working.",
            ],
            [
              <C key="a">data-mask-all-text</C>,
              "The loader’s script tag",
              "Hides all page text, not just fields. Replay: every piece of text is starred, and so are the title, alt, aria-label and placeholder attributes. Video: the box of every element that holds text is covered, and a page with thousands of text elements is covered whole. There is no opt-out: data-showbug-unmask does not apply to text. Text drawn in images or canvas, and the value of input buttons, still show.",
            ],
          ]}
        />
        <CodeBlock
          code={`<!-- Hide a customer's address but keep the layout -->
<div data-showbug-mask>12 Example Street, Pune</div>

<!-- Replace a whole panel with a placeholder box -->
<section data-showbug-block>…billing details…</section>

<!-- A harmless field you want to see in replays and in the video -->
<input name="search" data-showbug-unmask />

<!-- Hide all page text, not just fields: an attribute on the loader tag -->
<script src="${WEB_ORIGIN}/sdk/loader.js"
  data-key="pk_…" data-api="${API_ORIGIN}"
  data-mask-all-text async></script>`}
        />
      </Section>

      <Section id="video" title="The tab video">
        <p>
          The video is a real recording of the shared tab’s pixels, so page
          attributes cannot change what was on screen after the fact. Instead
          the widget draws the shared tab onto a canvas, paints solid boxes over
          the regions listed under “Hidden by default”, and records and sends
          only that canvas. If it cannot work out where the boxes go, it covers
          the whole frame.
        </p>
        <Callout
          tone="warn"
          title="The video still shows everything that is not covered"
        >
          <p>
            Plain text such as names, balances, an API key printed in a code
            block, and images are recorded as the user saw them. For a screen
            that must never be recorded that way, mark it with{" "}
            <C>data-showbug-block</C>, turn on <C>data-mask-all-text</C>, or
            keep the widget off that page.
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
            pixels wide) at most every 4 seconds, when the screen changes. The
            screenshots come from the masked video, so covered regions are boxes
            there too. After the report, the transcript, console errors, failed
            requests, clicks and page address are sent to it to write the
            summary.
          </li>
          <li>
            <strong>Your tracker</strong> (Linear, GitHub Issues or your
            webhook) receives the ticket: summary, steps, page address,
            identified user, browser, a transcript excerpt, console errors,
            failed requests, the last clicks and a link to the session. The link
            needs a dashboard sign-in.
          </li>
          <li>
            <strong>Slack</strong>, if a project posts to a channel, receives
            the title, severity, area, the first 400 characters of the summary,
            what was expected and what happened, the page address, the
            identified user, the project’s name and a link to the session.
          </li>
          <li>
            <strong>Amazon SES</strong> sends the notification emails your
            members chose (and invitations). A report email carries its title,
            severity, project, page address and the start of the summary; a
            mention email carries the comment.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
