import Link from "next/link";
import { DocPage } from "./_components/doc-page";
import { A, C, Section, Ul } from "./_components/prose";
import { docMetadata } from "./_lib/pages";

export const metadata = docMetadata("/docs");

const TOC = [
  ["what", "What Showbug does"],
  ["flow", "How a report flows"],
  ["recorded", "What a report contains"],
  ["requirements", "What your users need"],
  ["next", "Where to go next"],
] as const;

const FLOW = [
  [
    "Your page",
    "loader.js (about 5 KB compressed) adds a “Report a problem” button and keeps recent console and network activity in memory. Nothing is sent yet.",
  ],
  [
    "The user reports",
    "They share this tab and the microphone and describe the problem to a voice agent that sees the screen.",
  ],
  [
    "The SDK uploads",
    "Video every 5 seconds and the page replay as it happens; the transcript and diagnostics when they click Done.",
  ],
  [
    "Showbug summarises",
    "A summary, expected and actual behaviour and steps to reproduce are written from the session.",
  ],
  [
    "Your team acts",
    "The session is in your dashboard, and a ticket is created in your tracker if one is connected.",
  ],
] as const;

export default function OverviewPage() {
  return (
    <DocPage href="/docs" toc={TOC}>
      <Section id="what" title="What Showbug does">
        <p>
          Showbug adds a <strong>Report a problem</strong> button to your web
          app. When one of your users clicks it, they share the browser tab and
          talk through the problem with a voice agent. The agent sees the screen
          and asks the follow-up questions a developer would.
        </p>
        <p>
          Your team gets the screen recording with audio, a replay of the page,
          the console and network activity before and during the report, the
          conversation transcript, and a written summary with steps to
          reproduce. No more “it doesn’t work” with no details.
        </p>
      </Section>

      <Section id="flow" title="How a report flows">
        <ol
          className="rounded-md border border-border bg-card p-5"
          aria-label="Report flow"
        >
          {FLOW.map(([title, body], i) => (
            <li key={title} className="relative flex gap-4 pb-6 last:pb-0">
              {i < FLOW.length - 1 && (
                <span
                  aria-hidden="true"
                  className="absolute top-9 bottom-1 left-4 w-0.5 -translate-x-1/2 bg-border"
                />
              )}
              <span
                aria-hidden="true"
                className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary text-sm font-bold text-primary-foreground"
              >
                {i + 1}
              </span>
              <div className="pt-0.5">
                <p className="font-semibold">{title}</p>
                <p className="text-muted-foreground">{body}</p>
              </div>
            </li>
          ))}
        </ol>
      </Section>

      <Section id="recorded" title="What a report contains">
        <Ul>
          <li>
            <strong>Tab video and audio:</strong> the shared tab, the user’s
            microphone and the agent’s voice in one recording. Form fields are
            covered in the video; other text on screen is not.
          </li>
          <li>
            <strong>Page replay:</strong> a DOM recording of the page (rrweb).
            Form fields and editors are masked; other page text is recorded as
            shown. See <A href="/docs/privacy">Privacy and masking</A>.
          </li>
          <li>
            <strong>Diagnostics:</strong> console messages, and the method,
            address (no query string), status and timing of fetch and XHR
            requests. Headers and bodies are never collected.
          </li>
          <li>
            <strong>Context:</strong> the last clicks and in-app route changes,
            the page address without its query string, the browser, and the user
            you identify (optional).
          </li>
          <li>
            <strong>Transcript and summary:</strong> what the user and the agent
            said, then a summary, steps to reproduce and a severity.
          </li>
        </Ul>
      </Section>

      <Section id="requirements" title="What your users need">
        <Ul>
          <li>
            A desktop browser that can share a single tab. Chrome is supported;
            other Chromium browsers such as Edge should work but are not tested.
            Where recording is not possible, the button is not shown.
          </li>
          <li>
            A page served over HTTPS (<C>localhost</C> also works while you
            develop).
          </li>
          <li>
            To allow tab sharing and the microphone when the browser asks.
            Nothing is recorded before that.
          </li>
        </Ul>
      </Section>

      <Section id="next" title="Where to go next">
        <ul className="grid gap-3 sm:grid-cols-2">
          {[
            ["/docs/quick-start", "Developers", "Install it in five minutes"],
            ["/docs/sessions", "Product managers", "See what a report shows"],
            [
              "/docs/privacy",
              "Security reviewers",
              "What is recorded and hidden",
            ],
            [
              "/docs/tickets",
              "Engineering leads",
              "Send reports to your tracker",
            ],
          ].map(([href, who, what]) => (
            <li key={href}>
              <Link
                href={href}
                className="block h-full rounded-md border border-border p-4 outline-none hover:border-primary focus-visible:ring-3 focus-visible:ring-ring/60"
              >
                <span className="block text-sm text-muted-foreground">
                  {who}
                </span>{" "}
                <span className="font-semibold">{what} →</span>
              </Link>
            </li>
          ))}
        </ul>
      </Section>
    </DocPage>
  );
}
