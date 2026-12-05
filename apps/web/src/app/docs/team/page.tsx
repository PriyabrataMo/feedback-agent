import { DocPage } from "../_components/doc-page";
import { C, Callout, Ol, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/team");

const TOC = [
  ["roles", "Roles"],
  ["invite", "Inviting people"],
  ["manage", "Changing roles and removing people"],
  ["notifications", "Notifications"],
  ["audit", "Audit log"],
  ["usage", "Plan and usage"],
] as const;

const yes = "Yes";
const no = "No";

export default function TeamPage() {
  return (
    <DocPage href="/docs/team" toc={TOC}>
      <p>
        People belong to an <strong>organisation</strong>. Everyone in it can
        see all of its projects and sessions; their role decides what they can
        change. One person can be in several organisations.
      </p>

      <Section id="roles" title="Roles">
        <RefTable
          head={["Can…", "Viewer", "Member", "Admin", "Owner"]}
          rows={[
            ["See projects, keys, sessions and members", yes, yes, yes, yes],
            ["Leave the organisation", yes, yes, yes, yes],
            ["Choose your own notification emails", yes, yes, yes, yes],
            ["Triage sessions and write comments", no, yes, yes, yes],
            ["Create projects; edit origins, limits; pause", no, no, yes, yes],
            ["Create and revoke keys", no, no, yes, yes],
            ["Invite people; change and remove non-owners", no, no, yes, yes],
            ["Rename the organisation; see the audit log", no, no, yes, yes],
            [
              "Connect integrations; add Slack and other destinations",
              no,
              no,
              yes,
              yes,
            ],
            ["Retry a failed ticket", no, no, yes, yes],
            ["Make, demote or remove owners", no, no, no, yes],
          ]}
        />
        <p>
          A member can triage sessions and comment on them; otherwise a member
          sees what a viewer sees. An organisation always has at least one
          owner: the last owner cannot be demoted or removed.
        </p>
      </Section>

      <Section id="invite" title="Inviting people">
        <Ol>
          <li>
            Open <strong>Members</strong>, enter the person’s email address and
            choose a role. Only owners can invite another owner.
          </li>
          <li>
            Showbug emails them the invitation. If it does not arrive, copy the
            invite link that appears and send it to them yourself.
          </li>
          <li>
            They open the link and sign in with the invited address. A link used
            from a different account is refused, so a forwarded link is useless.
          </li>
        </Ol>
        <Ul>
          <li>An invite link works for 7 days.</li>
          <li>Inviting the same address again replaces the earlier invite.</li>
          <li>
            The Members page shows whether each invitation was sent, failed or
            accepted. Resend (or Retry, after a failure) emails a new link and
            ends the earlier one. An address can be emailed once a minute and
            five times an hour.
          </li>
          <li>Admins can revoke a pending invite from the Members page.</li>
        </Ul>
        <Callout title="Limits">
          <p>
            Up to 200 members and 100 pending invites per organisation, and 20
            organisations per person.
          </p>
        </Callout>
      </Section>

      <Section id="manage" title="Changing roles and removing people">
        <p>
          Admins can change the role of, or remove, anyone who is not an owner.
          Only an owner can make someone an owner or change an owner’s role.
          Anyone can leave an organisation, except its last owner.
        </p>
      </Section>

      <Section id="notifications" title="Notifications">
        <p>
          Showbug emails each person about what they chose, at the address they
          sign in with. Open <strong>Settings</strong> →{" "}
          <strong>Notifications</strong> (<strong>Choose emails</strong>) to
          change them. The choices are your own and apply to this organisation
          only; nobody else can change them.
        </p>
        <RefTable
          head={["Switch", "Emails you when…", "Default"]}
          rows={[
            ["Every new report", "Any report’s summary is written.", "Off"],
            [
              "High and critical reports",
              "A report is rated high or critical, even with the switch above off.",
              "On",
            ],
            [
              "Integrations that stop delivering",
              "Linear, GitHub, Slack or a webhook gives up on a report. Owners and admins only, at most once a day per destination.",
              "On",
            ],
            [
              "Mentions in comments",
              "Someone @mentions you on a session. The link opens the moment the comment is pinned to.",
              "On",
            ],
          ]}
        />
        <Ul>
          <li>
            A report email has the severity and title as its subject, the
            project, the page and the start of the summary, and a link to the
            session.
          </li>
          <li>
            A person gets at most 20 notification emails an hour. Past that,
            Showbug skips them until the hour has passed; the reports, comments
            and deliveries themselves are not affected.
          </li>
          <li>
            Test deliveries never send a failure email, and you are never
            emailed about your own mention.
          </li>
        </Ul>
      </Section>

      <Section id="audit" title="Audit log">
        <p>
          Admins and owners see the audit log under <strong>Settings</strong>:
          who created or changed projects and keys, invited, accepted, changed
          roles or removed members, and when.
        </p>
      </Section>

      <Section id="usage" title="Plan and usage">
        <p>
          Admins and owners open <strong>Settings</strong> →{" "}
          <strong>Usage</strong> to see the organisation’s plan and what it has
          used this month: reports, voice minutes, storage, deliveries, projects
          and seats, each project’s share, and the last six months. Months are
          calendar months in UTC. <strong>Export CSV</strong> downloads the
          month per project.
        </p>
        <Ul>
          <li>
            A report counts when a session ends with something said and its
            voice call connected.
          </li>
          <li>
            From 80% of the reports in the plan, and again at 100%, the
            dashboard shows admins and owners a notice. Nothing stops working;
            ask your Showbug contact to change the plan.
          </li>
          <li>
            The same figures are at <C>GET /orgs/{"{org}"}/usage</C> with a{" "}
            <C>usage:read</C> token, and <C>showbug usage</C> in the CLI.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
