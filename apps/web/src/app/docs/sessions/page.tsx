import { DocPage } from "../_components/doc-page";
import { A, C, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/sessions");

const TOC = [
  ["list", "The sessions list"],
  ["detail", "A session’s page"],
  ["triage", "Triage and saved views"],
  ["shortcuts", "Keyboard shortcuts"],
  ["playback", "Video, replay and transcript"],
  ["timeline", "Timeline"],
  ["ticket-status", "Ticket status"],
] as const;

export default function SessionsPage() {
  return (
    <DocPage href="/docs/sessions" toc={TOC}>
      <p>
        A <strong>session</strong> is one report: from the moment a user clicks
        Start recording until they click Done, the agent ends the call, they
        stop sharing, or the time limit is reached. Everyone in the organisation
        can view sessions, including viewers.
      </p>

      <Section id="list" title="The sessions list">
        <p>
          <strong>Sessions</strong> in the sidebar lists the organisation’s
          reports, newest first, across all projects or filtered to one. Each
          row shows when it started, the page it was recorded on, the project,
          the reporter (the <C>userId</C> you passed to identify, if any) and
          its status. Open a row to watch it.
        </p>
        <p>
          Narrow the list by project, status or time, and search the page,
          summary, reporter or session id from the box at the top. The filters,
          the search and the order are in the address, so a view can be shared
          or bookmarked. The list shows 50 at a time with the total above it;{" "}
          <strong>Load more</strong> adds the next 50. Click{" "}
          <strong>Created</strong> to switch between newest and oldest first.
        </p>
      </Section>

      <Section id="detail" title="A session’s page">
        <p>
          The title is the generated summary. Below it are the start and end
          times, the reporter, the browser, and how much was stored (video
          chunks and replay segments). If a ticket was created, a link to it and
          the steps to reproduce are shown.
        </p>
      </Section>

      <Section id="triage" title="Triage and saved views">
        <p>
          Every session has a <strong>state</strong> (New, Triaged, In progress,
          Resolved or Ignored), a <strong>priority</strong> (Urgent, High,
          Medium, Low or none) and an <strong>assignee</strong>, a member of the
          organisation. A new report starts as New and unassigned. Members,
          admins and owners change them from the bar under a session’s title, or
          for up to 100 sessions at once by ticking rows in the list; viewers
          see them. Every change is in the audit log.
        </p>
        <p>
          Filter the list by state (<strong>Open</strong> is New, Triaged and In
          progress), assignee and priority. The sidebar counts the{" "}
          <strong>New reports</strong> and the open sessions{" "}
          <strong>Assigned to me</strong>. With the list filtered, choose{" "}
          <strong>Save view</strong> to keep the filters under a name in the
          sidebar, for you or shared with the whole organisation. Its menu
          renames, shares or deletes it; an admin can also remove a shared view.
        </p>
      </Section>

      <Section id="shortcuts" title="Keyboard shortcuts">
        <p>
          <C>⌘ K</C> or <C>Ctrl K</C> opens the command menu: go to any page,
          project or view, search sessions, or triage the session on screen.{" "}
          <C>?</C> lists every shortcut.
        </p>
        <RefTable
          head={["Keys", "Where", "What"]}
          rows={[
            [<C key="k">/</C>, "Anywhere", "Search sessions"],
            [
              <C key="k">g s</C>,
              "Anywhere",
              "Go to sessions (g p projects, g m members, g t settings)",
            ],
            [
              <C key="k">j k</C>,
              "Sessions list",
              "Next and previous session; Enter opens it",
            ],
            [
              <C key="k">x</C>,
              "Sessions list",
              "Select the session, for a change to many at once",
            ],
            [
              <C key="k">1 – 5</C>,
              "List or session",
              "Set the state: New, Triaged, In progress, Resolved, Ignored",
            ],
            [<C key="k">e</C>, "List or session", "Resolve"],
            [<C key="k">i</C>, "List or session", "Assign to me"],
            [
              <C key="k">s p a</C>,
              "A session",
              "Choose the state, the priority or the assignee",
            ],
          ]}
        />
        <p>
          The single-key shortcuts can be turned off in the account menu, so
          they never fire by accident with speech input. <C>⌘ K</C> always
          works.
        </p>
      </Section>

      <Section id="playback" title="Video, replay and transcript">
        <Ul>
          <li>
            <strong>Video</strong>: the tab as the user saw it, with their voice
            and the agent’s.
          </li>
          <li>
            <strong>Page replay</strong>: the page rebuilt from the DOM
            recording, at 0.5×, 1×, 2× or 4×. The video follows the replay’s
            position. Masked content appears as described in{" "}
            <A href="/docs/privacy">Privacy and masking</A>.
          </li>
          <li>
            <strong>Transcript</strong>: the conversation, with times. Click a
            line to jump to that moment.
          </li>
        </Ul>
      </Section>

      <Section id="timeline" title="Timeline">
        <p>
          Everything that happened during the session, in order. Click an item
          to jump to it.
        </p>
        <RefTable
          head={["Item", "Meaning"]}
          rows={[
            ["Navigation", "An in-app route change, with the page title."],
            ["Console", "A console message from your page."],
            ["Console error", "A console error or warning."],
            [
              "Network",
              "A fetch or XHR request: method, address, status and time.",
            ],
            [
              "Failed request",
              "A request that failed or returned 400 or above.",
            ],
          ]}
        />
      </Section>

      <Section id="ticket-status" title="Ticket status">
        <RefTable
          head={["Status", "Meaning"]}
          rows={[
            [<C key="s">pending</C>, "Waiting for the summary to be written."],
            [
              <C key="s">creating</C>,
              "The ticket is being created in your tracker.",
            ],
            [<C key="s">created</C>, "Done. The ticket link is shown."],
            [
              <C key="s">failed</C>,
              "The tracker refused or was unreachable. The reason is shown; an admin can retry.",
            ],
            [
              <C key="s">skipped</C>,
              "No ticket was made: no tracker is connected, or the session reported nothing (no speech, no page errors, clicks or navigation). The session itself is complete.",
            ],
          ]}
        />
        <p>
          See <A href="/docs/tickets">Tickets</A> to connect a tracker.
        </p>
      </Section>
    </DocPage>
  );
}
