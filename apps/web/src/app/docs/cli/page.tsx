import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, H3, RefTable, Section, Ul } from "../_components/prose";
import { OriginCode } from "../_components/with-origins";
import type { Origins } from "../_lib/origins";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/cli");

const TOC = [
  ["install", "Install and run"],
  ["login", "Signing in and configuration"],
  ["commands", "Commands"],
  ["output", "Output and exit codes"],
  ["scripting", "Scripting"],
  ["destructive", "Destructive commands"],
] as const;

const RUN = `bunx @showbug/cli whoami`;

const INSTALL = `bun add --global @showbug/cli
# or
npm install --global @showbug/cli

showbug --version`;

const LOGIN = `showbug login
showbug whoami`;

const WHOAMI = `user:    Dana <dana@example.com>
org:     Acme (org_…), role admin
token:   GitHub Actions deploy (tok_…)
scopes:  keys:write, projects:write
expires: 2026-12-28T10:15:00Z`;

const LOGIN_STDIN = `printf '%s\\n' "$TOKEN" | showbug login`;

const LOGIN_OTHER = ({ api }: Origins) => `showbug login --api-url ${api}`;

const LOGIN_PASTE = `showbug login --scopes developer   # or full, or scope names
showbug login --paste               # paste a token you made in the dashboard`;

const INIT = `cd my-app
showbug init                 # asks which project, shows the diff, asks once
showbug init --yes --origin https://shop.example.com
showbug doctor --project prj_… --url http://localhost:3000`;

const API_CALL = `showbug api GET '/orgs/{org}/projects'
showbug api POST '/orgs/{org}/projects' --data '{"name": "Docs site"}'`;

const LIST = `ID     NAME            STATUS  ORIGINS
prj_…  Marketing site  active  https://www.example.com
prj_…  Docs site       active  -`;

const JSON_ERROR = `{"error":{"code":"not_found","message":"Not found, or you do not have access to it.","status":404}}`;

const JQ = `showbug projects list --json | jq -r '.projects[] | [.id, .name] | @tsv'`;

const RETRY_DEAD = `showbug deliveries list "$PROJECT" --status dead --all --json \\
  | jq -r '.deliveries[].id' \\
  | while read -r id; do
      showbug deliveries retry "$PROJECT" "$id" --json
    done`;

const EXIT_CODES = `showbug projects get "$PROJECT" --json > project.json 2> error.json
status=$?
if [ "$status" -eq 3 ]; then
  echo "The token is missing, expired or not allowed to do this." >&2
elif [ "$status" -ne 0 ]; then
  jq -r '.error.code' error.json >&2
fi
exit "$status"`;

const CI = ({ api }: Origins) =>
  `name: Preview
on: pull_request

jobs:
  showbug:
    runs-on: ubuntu-latest
    steps:
      - name: Create a Showbug project for this pull request
        env:
          SHOWBUG_TOKEN: \${{ secrets.SHOWBUG_TOKEN }}
          SHOWBUG_API_URL: ${api}
        run: |
          npm install --global @showbug/cli
          key=$(showbug projects create "PR \${{ github.event.number }}" \\
            --origin "https://pr-\${{ github.event.number }}.preview.example.com" \\
            --idempotency-key "preview-\${{ github.run_id }}" \\
            --json | jq -r '.keys[0].publicKey')
          echo "Showbug key: $key"
          echo "SHOWBUG_KEY=$key" >> "$GITHUB_ENV"`;

const REVOKE = `showbug keys revoke "$PROJECT" "$KEY" --yes`;

type Cmd = readonly [
  command: string,
  does: string,
  scope: string,
  asks?: string,
];

const GROUPS: readonly { title: string; commands: readonly Cmd[] }[] = [
  {
    title: "Sign in",
    commands: [
      [
        "login [--scopes <preset>] [--paste]",
        "Sign in from the browser with a one-time code, or save a token you paste.",
        "any",
      ],
      ["logout", "Delete the saved token.", "local"],
      [
        "whoami",
        "Show the user, organisation, scopes and expiry of the token.",
        "any",
      ],
    ],
  },
  {
    title: "Install and check",
    commands: [
      [
        "init [--project <project>] [--origin <url>] [--yes] [--dry-run]",
        "Install the widget in the app in this folder: detect the framework, pick or create the project, allow its localhost origin, add the script. Shows a diff first.",
        "projects:write, keys:write",
      ],
      [
        "doctor [--project <project>] [--url <url>]",
        "Check the config, the API, the token and, with flags, the project’s keys and origins and a page. Prints a fix for each problem; exits 1 if one failed.",
        "any",
      ],
      [
        "snippet <project> [--framework <name>]",
        "Print the script tag, with a live key, to add by hand.",
        "keys:read",
      ],
    ],
  },
  {
    title: "Organisation, members and audit log",
    commands: [
      ["org get", "Show the organisation.", "org:read"],
      ["org rename <name>", "Rename the organisation.", "org:write"],
      ["members list", "List members.", "members:read"],
      [
        "members role <user> <role>",
        "Change a member’s role: viewer, member or admin. A token cannot make an owner.",
        "members:write",
      ],
      ["members remove <user>", "Remove a member.", "members:write", "Yes"],
      ["invites list", "List pending invites.", "members:read"],
      [
        "invites create <email> --role <role>",
        "Invite someone. The invite is emailed, and its link is shown once.",
        "members:write",
      ],
      [
        "invites resend <invite>",
        "Email an invite again. This makes a new link and ends the old one.",
        "members:write",
      ],
      [
        "invites revoke <invite>",
        "Revoke a pending invite.",
        "members:write",
        "Yes",
      ],
      ["audit", "Show the audit log, newest first.", "audit:read"],
      [
        "usage [--period YYYY-MM]",
        "Show the plan and a month's usage, per project. Owners and admins.",
        "usage:read",
      ],
    ],
  },
  {
    title: "Projects, origins and keys",
    commands: [
      ["projects list", "List projects.", "projects:read"],
      [
        "projects get <project>",
        "Show a project and its keys.",
        "projects:read",
      ],
      [
        "projects create <name> [--origin <url>]",
        "Create a project. It comes with a Default key. Repeat --origin for more than one.",
        "projects:write",
      ],
      [
        "projects update <project> [flags]",
        "Change a project. Only the flags you pass change: --name, --status active or suspended (suspended is what the dashboard calls Paused), --limit name=n.",
        "projects:write",
      ],
      ["origins list <project>", "List the allowed origins.", "projects:read"],
      ["origins add <project> <origin>", "Allow an origin.", "projects:write"],
      [
        "origins remove <project> <origin>",
        "Stop allowing an origin.",
        "projects:write",
        "Yes",
      ],
      ["keys list <project>", "List a project’s SDK keys.", "keys:read"],
      [
        "keys create <project> [--label <label>]",
        "Create an SDK key.",
        "keys:write",
      ],
      [
        "keys revoke <project> <key>",
        "Revoke an SDK key.",
        "keys:write",
        "Yes",
      ],
    ],
  },
  {
    title: "Integrations, connections and deliveries",
    commands: [
      [
        "integrations list <project>",
        "List a project’s integrations.",
        "integrations:read",
      ],
      [
        "integrations add-webhook <project> --url <url> [--events <list>]",
        "Send signed events to a URL. The signing secret is shown once.",
        "integrations:write",
      ],
      [
        "integrations add-linear <project> --connection <id> [flags]",
        "Send the project’s reports to a Linear team through a connection: --team-id, --team-name, --label-ids, --linear-project-id. Without a team it waits in setup.",
        "integrations:write",
      ],
      [
        "integrations add-github <project> --connection <id> [flags]",
        "Send the project’s reports to a GitHub repository through a connection: --repo owner/name, --labels. Without a repository it waits in setup.",
        "integrations:write",
      ],
      [
        "integrations update <project> <integration> [flags]",
        "Change an integration. Only the flags you pass change.",
        "integrations:write",
      ],
      [
        "integrations test <project> <integration>",
        "Send a test delivery, or check the credentials.",
        "integrations:write",
      ],
      [
        "integrations rotate-secret <project> <integration>",
        "Make a new webhook signing secret. The old one works for 24 more hours.",
        "integrations:write",
        "Yes",
      ],
      [
        "integrations remove <project> <integration>",
        "Remove an integration and cancel its pending deliveries.",
        "integrations:write",
        "Yes",
      ],
      [
        "connections list",
        "List the organisation’s Linear and GitHub connections.",
        "integrations:read",
      ],
      [
        "connections connect-linear --api-key <key>",
        "Connect the organisation to Linear with an API key. Do this once; every project can then send through it.",
        "integrations:write",
      ],
      [
        "connections connect-github --github-token <token>",
        "Connect the organisation to GitHub with a token that can create issues.",
        "integrations:write",
      ],
      [
        "connections options <connection> [--team <id>] [--repo <owner/name>]",
        "List what a connection can target: Linear teams and labels, or GitHub repositories and labels.",
        "integrations:read",
      ],
      [
        "connections test <connection>",
        "Check a connection’s credentials with the provider.",
        "integrations:write",
      ],
      [
        "connections remove <connection>",
        "Disconnect, and remove every integration that sends through the connection.",
        "integrations:write",
        "Yes",
      ],
      [
        "deliveries list <project> [flags]",
        "List deliveries, newest first.",
        "integrations:read",
      ],
      [
        "deliveries retry <project> <delivery>",
        "Queue a failed delivery again.",
        "integrations:write",
      ],
    ],
  },
  {
    title: "Sessions",
    commands: [
      [
        "sessions list [flags]",
        "List sessions, newest first.",
        "sessions:read",
      ],
      [
        "sessions get <session>",
        "Show a session with its transcript and ticket state.",
        "sessions:read",
      ],
      [
        "sessions retry-tickets <session>",
        "Queue a session’s failed ticket deliveries again.",
        "integrations:write",
      ],
    ],
  },
  {
    title: "Any endpoint",
    commands: [
      [
        "api <method> <path> [--data <json>]",
        "Call any endpoint of the REST API.",
        "endpoint",
        "For DELETE",
      ],
    ],
  },
];

const EXIT = [
  ["0", "Success."],
  [
    "1",
    "The API answered with an error other than 401 or 403, or you answered no to a confirmation.",
  ],
  [
    "2",
    "Usage error: an unknown command, a missing argument or flag, or a destructive command run without a terminal and without --yes.",
  ],
  [
    "3",
    "Authentication: there is no token, or the API answered 401 or 403. That includes a token without the scope the command needs.",
  ],
  ["4", "Network error: the API could not be reached."],
] as const;

export default function CliPage() {
  return (
    <DocPage href="/docs/cli" toc={TOC}>
      <p>
        The Showbug CLI manages a Showbug account from a terminal or a script.
        It has a command for each common task, and <C>showbug api</C> calls any
        other endpoint of the <A href="/docs/rest-api">REST API</A>. It prints
        readable tables for people and JSON for scripts and AI agents, and it
        signs in with an <A href="/docs/api-tokens">API token</A>.
      </p>

      <Section id="install" title="Install and run">
        <p>
          The package is <C>@showbug/cli</C> and the command is <C>showbug</C>.
          It needs Bun or Node.js 20 or later. Run it without installing:
        </p>
        <CodeBlock code={RUN} />
        <p>
          <C>npx @showbug/cli</C> does the same with Node.js. To install it, so
          that <C>showbug</C> is on your path:
        </p>
        <CodeBlock code={INSTALL} />
        <p>
          The examples below use <C>showbug</C>. If you have not installed it,
          put <C>bunx @showbug/cli</C> in its place.
        </p>
      </Section>

      <Section id="login" title="Signing in and configuration">
        <CodeBlock code={LOGIN} />
        <p>
          <C>showbug login</C> opens the dashboard with a short code. Check the
          code matches the one in your terminal, choose the organisation and
          approve; the CLI saves the new API token. The code lasts ten minutes
          and works once. The token is read-only unless you ask for more, and
          you can revoke it under <strong>Settings → API tokens</strong> (see{" "}
          <A href="/docs/api-tokens">API tokens</A>):
        </p>
        <CodeBlock code={LOGIN_PASTE} />
        <p>
          <C>whoami</C> shows who the token acts for:
        </p>
        <CodeBlock code={WHOAMI} />
        <p>
          In a script, pipe the token in, or skip <C>login</C> and set the
          environment variable <C>SHOWBUG_TOKEN</C>, which the CLI reads on
          every run:
        </p>
        <CodeBlock code={LOGIN_STDIN} />
        <p>
          The CLI calls production’s API unless you give it another address. To
          use another environment, add its address when you log in; it is saved
          with the token. For this environment:
        </p>
        <OriginCode code={LOGIN_OTHER} />
        <p>
          <C>showbug logout</C> deletes the saved token.
        </p>
        <p>
          In an app’s folder, <C>showbug init</C> detects Next.js, React or
          plain HTML, picks or creates the project, allows the dev server’s
          localhost origin and adds the script (in Next.js, the public key goes
          in <C>.env.local</C>). <C>showbug doctor</C> checks the config, the
          token, the API, the project’s keys and origins and, with <C>--url</C>,
          the page itself, and prints a fix for each problem.
        </p>
        <CodeBlock code={INIT} />
        <RefTable
          head={["Setting", "Flag", "Environment variable", "Default"]}
          rows={[
            [
              "API token",
              <C key="f">--token</C>,
              <C key="e">SHOWBUG_TOKEN</C>,
              "The token saved by login",
            ],
            [
              "API address",
              <C key="f">--api-url</C>,
              <C key="e">SHOWBUG_API_URL</C>,
              <C key="d">https://api.showbugai.com</C>,
            ],
            [
              "Organisation id",
              <C key="f">--org</C>,
              <C key="e">SHOWBUG_ORG</C>,
              "The token’s own organisation, which the CLI looks up",
            ],
          ]}
        />
        <p>
          A flag beats the environment, the environment beats the saved file,
          and the saved file beats the default. The file is{" "}
          <C>~/.config/showbug/config.json</C>, or <C>showbug/config.json</C>{" "}
          under <C>$XDG_CONFIG_HOME</C> if that is set. It holds the token, the
          API address and the organisation, and is readable only by you. Treat
          it like a password. In CI, prefer <C>SHOWBUG_TOKEN</C> from your
          secret store.
        </p>
      </Section>

      <Section id="commands" title="Commands">
        <p>
          <C>showbug --help</C> lists every command, and{" "}
          <C>showbug &lt;command&gt; --help</C> shows one command’s arguments
          and flags. <C>&lt;project&gt;</C>, <C>&lt;key&gt;</C>,{" "}
          <C>&lt;integration&gt;</C>, <C>&lt;connection&gt;</C>,{" "}
          <C>&lt;delivery&gt;</C>, <C>&lt;session&gt;</C>, <C>&lt;user&gt;</C>{" "}
          and <C>&lt;invite&gt;</C> are ids, as the matching <C>list</C> command
          shows them. Scope is what the token needs.
        </p>
        {GROUPS.map(({ title, commands }) => (
          <div key={title} className="space-y-3">
            <H3>{title}</H3>
            <RefTable
              head={["Command", "What it does", "Scope", "Asks first"]}
              rows={commands.map(([command, does, scope, asks]) => [
                <C key="c">{command}</C>,
                does,
                scope === "any" ? (
                  "Any token"
                ) : scope === "local" ? (
                  "None"
                ) : scope === "endpoint" ? (
                  "What the endpoint needs"
                ) : (
                  <C key="s">{scope}</C>
                ),
                asks ?? "",
              ])}
            />
          </div>
        ))}
        <Ul>
          <li>
            <C>deliveries list</C> takes <C>--status</C> (pending, running,
            succeeded, dead or cancelled), <C>--destination &lt;id&gt;</C> and{" "}
            <C>--session &lt;id&gt;</C>. <C>sessions list</C> takes{" "}
            <C>--project &lt;id&gt;</C> and <C>--status</C> (active, ended or
            abandoned).
          </li>
          <li>
            <C>deliveries list</C>, <C>sessions list</C> and <C>audit</C> are
            paged. Add <C>--limit &lt;n&gt;</C> and{" "}
            <C>--cursor &lt;cursor&gt;</C> to page by hand, or <C>--all</C> to
            follow every page and get one merged answer.
          </li>
          <li>
            <C>integrations update</C> takes <C>--paused true|false</C>,{" "}
            <C>--url</C> and <C>--events</C> for a webhook; <C>--team-id</C>,{" "}
            <C>--team-name</C>, <C>--label-ids</C> and{" "}
            <C>--linear-project-id</C> for Linear; and <C>--repo</C> and{" "}
            <C>--labels</C> for GitHub.
          </li>
          <li>
            Linear and GitHub are connected once for the organisation, with{" "}
            <C>connections connect-linear</C> or{" "}
            <C>connections connect-github</C>, which print the connection’s id.
            Then <C>integrations add-linear</C> or{" "}
            <C>integrations add-github</C> sends a project’s reports through it.{" "}
            <C>connections options</C> lists the teams and repositories to pick
            from.
          </li>
          <li>
            <C>connections connect-github</C> takes the GitHub token as{" "}
            <C>--github-token</C>, so it never gets mixed up with your Showbug
            token (<C>--token</C>, <C>SHOWBUG_TOKEN</C> or <C>login</C>).
          </li>
          <li>
            Commands that create something send an <C>Idempotency-Key</C>, a new
            one each time. Pass your own with <C>--idempotency-key</C>.
          </li>
        </Ul>
        <p>
          <C>api</C> calls any endpoint. Paths are under <C>/api/v1</C>, and{" "}
          <C>{"{org}"}</C> becomes your organisation’s id. <C>--data</C> takes
          JSON, <C>@file</C> to read a file, or <C>-</C> to read standard input.
        </p>
        <CodeBlock code={API_CALL} />
      </Section>

      <Section id="output" title="Output and exit codes">
        <Ul>
          <li>
            <strong>For people.</strong> A list prints as a table and one thing
            prints as <C>name: value</C> lines. Any token in the output shows as{" "}
            <C>sbp_…</C> and its last four characters, so a token does not end
            up in a terminal log.
          </li>
          <li>
            <strong>
              <C>--json</C>
            </strong>{" "}
            prints the API’s JSON answer on one line to standard output. Errors
            then go to standard error as JSON. A delete that has no body prints{" "}
            <C>{'{"ok":true}'}</C>.
          </li>
          <li>
            <strong>Retries.</strong> Reads, deletes and creates are tried
            again, up to three times, after a network error, <C>429</C>,{" "}
            <C>502</C>, <C>503</C> or <C>504</C>, waiting as long as{" "}
            <C>Retry-After</C> says. Other changes, such as an update, are not
            retried, because they could be applied twice.
          </li>
        </Ul>
        <p>
          For example, <C>showbug projects list</C> prints:
        </p>
        <CodeBlock code={LIST} />
        <p>
          With <C>--json</C>, a failure looks like this on standard error:
        </p>
        <CodeBlock code={JSON_ERROR} />
        <p>The exit code says what kind of failure it was:</p>
        <RefTable
          head={["Code", "Meaning"]}
          rows={EXIT.map(([code, meaning]) => [<C key="c">{code}</C>, meaning])}
        />
      </Section>

      <Section id="scripting" title="Scripting">
        <p>
          Use <C>--json</C> in scripts and read the answer with <C>jq</C>. The
          JSON is the same as the REST API’s, so the field names on the{" "}
          <A href="/docs/rest-api#examples">REST API</A> page apply.
        </p>
        <CodeBlock code={JQ} />
        <p>Retry every failed delivery of a project:</p>
        <CodeBlock code={RETRY_DEAD} />
        <p>Act on the exit code, and read the error from standard error:</p>
        <CodeBlock code={EXIT_CODES} />
        <p>
          A CI job that creates a project for each pull request and prints its
          key. The token needs only <C>projects:write</C>, and a new project
          comes with its first key, so no other call is needed. The idempotency
          key means that re-running the job returns the same project instead of
          making another.
        </p>
        <OriginCode code={CI} />
      </Section>

      <Section id="destructive" title="Destructive commands">
        <p>
          A command that deletes or revokes something asks before it runs:{" "}
          <C>keys revoke</C>, <C>origins remove</C>, <C>integrations remove</C>,{" "}
          <C>integrations rotate-secret</C>, <C>connections remove</C>,{" "}
          <C>members remove</C>, <C>invites revoke</C>, and <C>api</C> with{" "}
          <C>DELETE</C>. <C>--help</C> on a command says if it does.
        </p>
        <Ul>
          <li>
            In a terminal, the command says what it will do and waits for{" "}
            <C>y</C>. Any other answer cancels it, nothing changes, and the exit
            code is 1.
          </li>
          <li>
            Without a terminal, in a script, a CI job or an agent, it refuses to
            run and exits with code 2 unless you pass <C>--yes</C> (or <C>-y</C>
            ).
          </li>
        </Ul>
        <CodeBlock code={REVOKE} />
        <p>
          Only pass <C>--yes</C> when the ids come from somewhere you trust.
          Give a token that an agent uses only the write scopes its task needs,
          so a wrong command is refused by the API as well.
        </p>
      </Section>
    </DocPage>
  );
}
