import { DocPage } from "../_components/doc-page";
import { A, C, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/limits");

const TOC = [
  ["project", "Project limits"],
  ["reached", "When a limit is reached"],
  ["session", "Per report"],
  ["account", "Organisations and projects"],
] as const;

export default function LimitsPage() {
  return (
    <DocPage href="/docs/limits" toc={TOC}>
      <Section id="project" title="Project limits">
        <p>
          Admins set these on the project’s page. They cap what a copied key can
          cost you, and they let you stop reports without touching your site.
        </p>
        <RefTable
          head={["Limit", "Default", "Range", "Counted over"]}
          rows={[
            ["Longest report", "180 s (3 min)", "30 to 600 s", "One report"],
            ["Reports per hour", "30", "0 to 300", "The last 60 minutes"],
            ["Reports per month", "1,000", "0 to 10,000", "The last 30 days"],
            [
              "Reports per visitor address per hour",
              "10",
              "0 to 60",
              "The clock hour, per project",
            ],
          ]}
        />
        <p>
          Every report started counts, whether or not it was finished. A count
          of 0 stops new reports. An IPv6 visitor counts as the network they are
          on.
        </p>
      </Section>

      <Section id="reached" title="When a limit is reached">
        <Ul>
          <li>
            Hourly or monthly limit: the widget tells the user “Too many reports
            right now. Try again in a few minutes.” Nothing is recorded.
          </li>
          <li>
            Per visitor address: “You’ve started several reports from this
            network recently. Please try again later.”
          </li>
          <li>
            The organisation’s daily ceiling (see below): “Reporting is
            unavailable for today on this site. Please try again tomorrow.” If
            the platform as a whole is at its daily ceiling: “Reporting is at
            capacity right now. Please try again later.”
          </li>
          <li>
            Longest report: the report ends by itself, the voice assistant’s
            call is ended by Showbug’s server at the same moment, and the report
            is saved like any other. The user sees “Thank you! Your report was
            sent. The session time limit was reached.”
          </li>
        </Ul>
      </Section>

      <Section id="session" title="Per report">
        <p>Fixed by the platform:</p>
        <RefTable
          head={["What", "Limit"]}
          rows={[
            ["Transcript", "200 turns, each up to 4,000 characters"],
            [
              "Console messages kept",
              "The last 100, each up to 1,000 characters",
            ],
            ["Network requests kept", "The last 100"],
            ["Clicks kept", "The last 10"],
            ["Replay upload", "1 MB per batch, 400 batches"],
            [
              <span key="u">
                <C>identify()</C> values
              </span>,
              "200 characters each",
            ],
          ]}
        />
      </Section>

      <Section id="account" title="Organisations and projects">
        <RefTable
          head={["What", "Limit"]}
          rows={[
            [
              "Projects per organisation",
              "50 (one being deleted does not count)",
            ],
            ["Active keys per project", "10"],
            ["Allowed origins per project", "50"],
            ["Members per organisation", "200"],
            ["Pending invites per organisation", "100"],
            ["Organisations per person", "20"],
            [
              "Reports an organisation may start in 24 hours",
              "200, across all its projects",
            ],
          ]}
        />
        <p>
          Need more? Ask your Showbug contact. Storage retention is covered in
          the <A href="/docs/faq#retention">FAQ</A>.
        </p>
      </Section>
    </DocPage>
  );
}
