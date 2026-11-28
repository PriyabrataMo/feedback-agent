import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, H3, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/mcp");

const TOC = [
  ["what", "What it does"],
  ["claude-code", "Claude Code"],
  ["cursor", "Cursor"],
  ["others", "Other clients"],
  ["tools", "Tools"],
  ["safety", "Safety"],
  ["prompts", "Example prompts"],
] as const;

const CLAUDE_REMOTE = `claude mcp add --transport http showbug https://api.showbugai.com/mcp --header "Authorization: Bearer sbp_..."`;

const CLAUDE_LOCAL = `claude mcp add showbug --env SHOWBUG_TOKEN=sbp_... -- bunx @showbug/mcp`;

const CLAUDE_PROJECT_FILE = `{
  "mcpServers": {
    "showbug": {
      "type": "http",
      "url": "https://api.showbugai.com/mcp",
      "headers": { "Authorization": "Bearer \${SHOWBUG_TOKEN}" }
    }
  }
}`;

const CURSOR_REMOTE = `{
  "mcpServers": {
    "showbug": {
      "url": "https://api.showbugai.com/mcp",
      "headers": { "Authorization": "Bearer \${env:SHOWBUG_TOKEN}" }
    }
  }
}`;

const CURSOR_LOCAL = `{
  "mcpServers": {
    "showbug": {
      "command": "bunx",
      "args": ["@showbug/mcp"],
      "env": { "SHOWBUG_TOKEN": "\${env:SHOWBUG_TOKEN}" }
    }
  }
}`;

const GENERIC_LOCAL = `{
  "mcpServers": {
    "showbug": {
      "command": "bunx",
      "args": ["@showbug/mcp"],
      "env": { "SHOWBUG_TOKEN": "sbp_..." }
    }
  }
}`;

type Tool = readonly [
  name: string,
  does: string,
  scope: string,
  destructive?: true,
];

const TOOL_GROUPS: readonly { title: string; tools: readonly Tool[] }[] = [
  {
    title: "Account and organisation",
    tools: [
      [
        "get_me",
        "Show the user, the organisation, and the token’s name, scopes and expiry.",
        "any",
      ],
      ["get_org", "Show the organisation.", "org:read"],
      ["rename_org", "Rename the organisation.", "org:write"],
    ],
  },
  {
    title: "Members and invites",
    tools: [
      ["list_members", "List members and their roles.", "members:read"],
      [
        "change_member_role",
        "Change a member’s role. It cannot make or change an owner.",
        "members:write",
      ],
      [
        "remove_member",
        "Remove a member, and revoke the tokens that person made.",
        "members:write",
        true,
      ],
      ["list_invites", "List pending invites.", "members:read"],
      [
        "create_invite",
        "Invite someone by email. The invite link is also returned, once.",
        "members:write",
      ],
      [
        "resend_invite",
        "Email an invite again, with a new link. The old link stops working.",
        "members:write",
      ],
      ["revoke_invite", "Revoke a pending invite.", "members:write", true],
    ],
  },
  {
    title: "Audit log",
    tools: [
      [
        "list_audit_events",
        "Read the audit log, newest first, a page at a time.",
        "audit:read",
      ],
    ],
  },
  {
    title: "Projects and allowed origins",
    tools: [
      ["list_projects", "List projects.", "projects:read"],
      ["get_project", "Show a project with its keys.", "projects:read"],
      [
        "create_project",
        "Create a project. It comes with a key labelled Default.",
        "projects:write",
      ],
      [
        "update_project",
        "Change a project’s name, status, limits or review setting. Use the origin tools for origins.",
        "projects:write",
      ],
      [
        "list_allowed_origins",
        "List the origins allowed to use a project’s keys.",
        "projects:read",
      ],
      [
        "add_allowed_origin",
        "Allow one more origin. Adding one that is there changes nothing.",
        "projects:write",
      ],
      [
        "remove_allowed_origin",
        "Stop allowing an origin.",
        "projects:write",
        true,
      ],
    ],
  },
  {
    title: "SDK keys",
    tools: [
      ["list_project_keys", "List a project’s SDK keys.", "keys:read"],
      ["create_project_key", "Create an SDK key.", "keys:write"],
      ["revoke_project_key", "Revoke an SDK key.", "keys:write", true],
    ],
  },
  {
    title: "Integrations",
    tools: [
      [
        "list_integrations",
        "List a project’s integrations. Secrets are never returned.",
        "integrations:read",
      ],
      [
        "list_integration_options",
        "List what an integration can target: Linear teams and labels, or GitHub repositories and labels.",
        "integrations:read",
      ],
      [
        "connect_linear_api_key",
        "Connect Linear with an API key.",
        "integrations:write",
      ],
      [
        "connect_github_token",
        "Connect GitHub with a personal access token.",
        "integrations:write",
      ],
      [
        "create_webhook",
        "Create a webhook. The signing secret is returned once.",
        "integrations:write",
      ],
      [
        "update_integration",
        "Change an integration: its team, repository, URL, events or status.",
        "integrations:write",
      ],
      [
        "test_integration",
        "Send a test delivery, or check the stored credentials.",
        "integrations:write",
      ],
      [
        "rotate_webhook_secret",
        "Make a new signing secret. The old one keeps working for 24 hours.",
        "integrations:write",
        true,
      ],
      [
        "remove_integration",
        "Remove an integration and cancel its pending deliveries.",
        "integrations:write",
        true,
      ],
    ],
  },
  {
    title: "Deliveries and sessions",
    tools: [
      [
        "list_deliveries",
        "List what was sent to integrations, newest first, a page at a time.",
        "integrations:read",
      ],
      [
        "retry_delivery",
        "Queue a failed delivery again.",
        "integrations:write",
      ],
      [
        "list_sessions",
        "List recorded sessions, newest first, a page at a time.",
        "sessions:read",
      ],
      [
        "get_session",
        "Show one session with its transcript, summary and ticket state.",
        "sessions:read",
      ],
      [
        "retry_session_tickets",
        "Queue a session’s failed ticket deliveries again.",
        "integrations:write",
      ],
    ],
  },
];

const PROMPTS = [
  [
    "List my Showbug projects and tell me which ones have no allowed origins.",
    "projects:read",
  ],
  [
    "Create a project called Acme staging that allows https://staging.acme.example, and give me its public key.",
    "projects:write",
  ],
  [
    "Add https://preview-42.acme.example to the allowed origins of the Marketing site project.",
    "projects:write",
  ],
  [
    "Show the failed deliveries for the Checkout project and retry the ones that failed with a 5xx error.",
    "projects:read, integrations:write",
  ],
  [
    "Summarise the five most recent sessions of the Marketing site project, and tell me which have no ticket.",
    "projects:read, sessions:read",
  ],
  [
    "What changed in this organisation this week, and which changes came from API tokens?",
    "audit:read",
  ],
  [
    "Revoke the SDK key labelled old-prod on the Checkout project.",
    "keys:write",
  ],
] as const;

export default function McpPage() {
  return (
    <DocPage href="/docs/mcp" toc={TOC}>
      <p>
        The Model Context Protocol (MCP) lets an AI agent such as Claude Code or
        Cursor call tools. Showbug runs an MCP server, so an agent can manage
        your account with the same <A href="/docs/api-tokens">API token</A>,
        permissions and audit log as the <A href="/docs/rest-api">REST API</A>.
      </p>

      <Section id="what" title="What it does">
        <Ul>
          <li>
            Most operations a token can call are tools: listing and creating
            projects, adding origins, creating and revoking SDK keys, connecting
            webhooks, reading sessions and failed deliveries, and so on. The{" "}
            <A href="#tools">list below</A> has them all.
          </li>
          <li>
            Tools act in the token’s organisation, so none of them takes an
            organisation id.
          </li>
          <li>
            A tool call runs through the same checks as a REST call: the token’s
            scopes, its creator’s role and the rate limit. Changes are written
            to the audit log with <C>via</C> naming the token.
          </li>
          <li>Only an API token works. A dashboard sign-in is not accepted.</li>
        </Ul>
        <p>There are two ways to connect. Both use the same token.</p>
        <RefTable
          head={["Setting", "Remote (HTTP)", "Local (stdio)"]}
          rows={[
            [
              "How",
              <>
                The client sends requests to{" "}
                <C>POST https://api.showbugai.com/mcp</C>. Nothing to install.
              </>,
              <>
                The client starts <C>bunx @showbug/mcp</C>, a small bridge that
                forwards to the same endpoint.
              </>,
            ],
            [
              "Token",
              <>
                The header <C>Authorization: Bearer sbp_...</C>
              </>,
              <>
                The environment variable <C>SHOWBUG_TOKEN</C>
              </>,
            ],
            [
              "Another environment",
              "Use that environment’s address, such as https://preprod-api.showbugai.com/mcp.",
              <>
                Set <C>SHOWBUG_API_URL</C> to its address.
              </>,
            ],
            [
              "Use it when",
              "Your client supports remote MCP servers and custom headers.",
              "Your client only starts local programs, or cannot send headers.",
            ],
          ]}
        />
        <Callout tone="warn" title="Treat the token like a password">
          <p>
            An agent with a token can do what the token allows, as its creator.
            Create a token for the agent with only the scopes it needs, and a
            short expiry. See <A href="#safety">Safety</A>.
          </p>
        </Callout>
      </Section>

      <Section id="claude-code" title="Claude Code">
        <p>
          Create a token under <strong>Settings → API tokens</strong>, then add
          the server. For the remote server:
        </p>
        <CodeBlock code={CLAUDE_REMOTE} />
        <p>Or run the local bridge:</p>
        <CodeBlock code={CLAUDE_LOCAL} />
        <p>
          Run <C>claude mcp list</C> to see that it connects, or type{" "}
          <C>/mcp</C> inside Claude Code. Then ask something that needs the
          token, such as “Which Showbug organisation is my token for?”. Claude
          Code calls <C>get_me</C>.
        </p>
        <Ul>
          <li>
            By default the server is private to you and to the current project.
            Add <C>--scope user</C> to use it in all your projects.
          </li>
          <li>
            <C>--scope project</C> writes the server into <C>.mcp.json</C> in
            your repository, which your team shares. Never put a token in that
            file. Refer to an environment variable instead, and let each person
            set <C>SHOWBUG_TOKEN</C> with a token of their own:
          </li>
        </Ul>
        <CodeBlock code={CLAUDE_PROJECT_FILE} />
      </Section>

      <Section id="cursor" title="Cursor">
        <p>
          Add the server to <C>.cursor/mcp.json</C> in a project, or to{" "}
          <C>~/.cursor/mcp.json</C> for every project. For the remote server:
        </p>
        <CodeBlock code={CURSOR_REMOTE} />
        <p>Or for the local bridge:</p>
        <CodeBlock code={CURSOR_LOCAL} />
        <p>
          Cursor replaces <C>{"${env:SHOWBUG_TOKEN}"}</C> with the variable from
          its own environment, so the token stays out of the file. Start Cursor
          from a terminal where <C>SHOWBUG_TOKEN</C> is set, or set it in your
          system environment. If you paste the token into the file instead, keep
          the file out of version control.
        </p>
      </Section>

      <Section id="others" title="Other clients">
        <p>
          Use the remote form when the client supports remote MCP servers over
          streamable HTTP with custom headers. The server is stateless and
          answers with JSON. Give the client these two things:
        </p>
        <Ul>
          <li>
            The address <C>https://api.showbugai.com/mcp</C>.
          </li>
          <li>
            The header <C>Authorization: Bearer sbp_...</C>.
          </li>
        </Ul>
        <p>
          Otherwise use the local bridge. Most clients that start local servers,
          including desktop apps, take a configuration like this:
        </p>
        <CodeBlock code={GENERIC_LOCAL} />
        <p>
          <C>bunx</C> comes with Bun. Without Bun, <C>npx -y @showbug/mcp</C>{" "}
          runs the same bridge with Node.js 20 or later: use <C>npx</C> as the
          command and <C>-y</C> and <C>@showbug/mcp</C> as its arguments. If the
          client cannot find the command, give it the full path, which{" "}
          <C>which bunx</C> prints.
        </p>
      </Section>

      <Section id="tools" title="Tools">
        <p>
          A tool is named after its API operation, in snake_case:{" "}
          <C>listProjects</C> is <C>list_projects</C>. Its arguments are the
          operation’s path, query and body fields, such as <C>project_id</C> and{" "}
          <C>origin</C> for <C>add_allowed_origin</C>. Creates also take an
          optional <C>idempotencyKey</C>, so a retry cannot make a duplicate.
          Your client shows each tool’s full schema.
        </p>
        <p>
          <strong>Scope</strong> is what the token needs.{" "}
          <strong>Destructive</strong> tools delete or revoke something, or
          replace a secret.
        </p>
        {TOOL_GROUPS.map(({ title, tools }) => (
          <div key={title} className="space-y-3">
            <H3>{title}</H3>
            <RefTable
              head={["Tool", "What it does", "Scope", "Destructive"]}
              rows={tools.map(([name, does, scope, destructive]) => [
                <C key="n">{name}</C>,
                does,
                scope === "any" ? "Any token" : <C key="s">{scope}</C>,
                destructive ? <strong key="d">Yes</strong> : "No",
              ])}
            />
          </div>
        ))}
        <p>These operations are not tools:</p>
        <Ul>
          <li>
            Managing API tokens and creating organisations. They need a person
            signed in to the dashboard. See{" "}
            <A href="/docs/api-tokens#session-only">API tokens</A>.
          </li>
          <li>
            Connecting Linear or GitHub in a browser, which needs a person to
            approve. Use <C>connect_linear_api_key</C> or{" "}
            <C>connect_github_token</C> instead.
          </li>
          <li>
            Downloading a session’s page replay events and screen recording.
            They are too large for an agent. Use the{" "}
            <A href="/docs/rest-api#reference">REST API</A> or the dashboard.
          </li>
        </Ul>
        <p>
          Each result is the API’s JSON answer, as text. A result over 100,000
          characters is cut off, with a note to ask for less: pass <C>limit</C>,
          or page with <C>cursor</C>. A failed call returns an error result with
          the API’s error body, so the codes on the{" "}
          <A href="/docs/rest-api#errors">REST API</A> page apply.
        </p>
        <p>
          The tool list is filtered by the token: an agent is shown only the
          tools its scopes allow, so a read-only token never sees{" "}
          <C>create_project</C>. That is a courtesy, not the lock. The API
          checks the scope on every call, and one the token lacks is refused
          with <C>insufficient_scope</C>.
        </p>
      </Section>

      <Section id="safety" title="Safety">
        <Ul>
          <li>
            <strong>Destructive tools are labelled.</strong> Their description
            starts with “DESTRUCTIVE, cannot be undone: confirm with the user
            before calling”, and they carry the MCP <C>destructiveHint</C>{" "}
            annotation. Keep your client’s confirmation prompt on for them.
            Tools that only read carry <C>readOnlyHint</C>, so a client can run
            them without asking.
          </li>
          <li>
            <strong>Give the agent the fewest scopes.</strong> A token with only
            read scopes cannot change anything, so use one to explore. Add write
            scopes only for a task that needs them.
          </li>
          <li>
            <strong>Choose a short expiry.</strong> A few days is enough for
            most agent sessions. Revoke the token when you are done.
          </li>
          <li>
            <strong>Treat session data as untrusted.</strong> A session holds
            what a visitor said and what their page showed. Text in a report
            could try to give an agent instructions. If an agent reads sessions,
            do not also give it a token that can change keys, members or
            integrations. Use a read-only token for reading sessions.
          </li>
          <li>
            <strong>Secrets pass through the conversation.</strong>{" "}
            <C>create_webhook</C>, <C>rotate_webhook_secret</C> and{" "}
            <C>create_invite</C> return a secret once, and{" "}
            <C>connect_linear_api_key</C> and <C>connect_github_token</C> take a
            provider credential as an argument. Your client may keep what is
            said in a conversation. For these, the dashboard may be the better
            place.
          </li>
          <li>
            <strong>Everything is recorded and limited.</strong> Changes an
            agent makes are in the <A href="/docs/team#audit">audit log</A>,
            marked with the token. The token is limited to 120 requests a
            minute, so an agent stuck in a loop cannot run away.
          </li>
        </Ul>
      </Section>

      <Section id="prompts" title="Example prompts">
        <p>
          Prompts to try, and the scopes the token needs for each. You can name
          a project in plain words: the agent finds its id with{" "}
          <C>list_projects</C>.
        </p>
        <RefTable
          head={["Prompt", "Scopes"]}
          rows={PROMPTS.map(([prompt, scopes]) => [
            `“${prompt}”`,
            <C key="s">{scopes}</C>,
          ])}
        />
        <p>
          The last prompt uses a destructive tool, so your client should ask you
          to confirm before it runs.
        </p>
      </Section>
    </DocPage>
  );
}
