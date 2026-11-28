import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Ol, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/api-tokens");

const TOC = [
  ["what", "What a token is"],
  ["create", "Creating a token"],
  ["browser-login", "Sign in from the CLI"],
  ["scopes", "Scopes"],
  ["expiry", "Expiry"],
  ["revoke", "Revoking and rotating"],
  ["activity", "Last used and the audit log"],
  ["session-only", "Why only a signed-in admin can create one"],
  ["rate-limits", "Rate limits"],
  ["practice", "Good practice"],
] as const;

const SCOPES = [
  ["org:read", "View the organisation."],
  ["org:write", "Rename the organisation."],
  ["projects:read", "View projects, their limits and allowed origins."],
  [
    "projects:write",
    "Create projects; change names, limits, status and allowed origins.",
  ],
  ["keys:read", "View SDK keys."],
  ["keys:write", "Create and revoke SDK keys."],
  ["members:read", "View members and pending invites."],
  ["members:write", "Change roles, remove members, send and revoke invites."],
  ["integrations:read", "View integrations and the delivery log."],
  [
    "integrations:write",
    "Connect, change, test and remove integrations; retry deliveries and tickets.",
  ],
  ["sessions:read", "View recorded sessions, replays and tickets."],
  ["audit:read", "Read the audit log."],
] as const;

const JOBS = [
  [
    "An agent that explores your account and cannot change it",
    "org:read, projects:read, keys:read, members:read, integrations:read, sessions:read",
  ],
  ["A CI job that creates a project and prints its key", "projects:write"],
  ["A job that adds a preview URL to a project", "projects:write"],
  [
    "A job that sends reports to a webhook",
    "projects:read, integrations:write",
  ],
  ["A report on who changed what", "audit:read"],
] as const;

const BROWSER_LOGIN = `showbug login                      # read-only
showbug login --scopes developer   # projects, SDK keys and integrations, and viewing sessions
showbug login --scopes full        # every permission`;

const CHECK = `curl https://api.showbugai.com/api/v1/me \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN"`;

const ME = `{
  "user": { "id": "usr_…", "email": "dana@example.com", "name": "Dana", "pictureUrl": null },
  "orgs": [
    { "id": "org_…", "name": "Acme", "slug": "acme", "status": "active", "role": "admin" }
  ],
  "token": {
    "id": "tok_…",
    "name": "GitHub Actions deploy",
    "scopes": ["keys:write", "projects:write"],
    "expiresAt": "2026-12-28T10:15:00Z"
  }
}`;

const AUDIT_EVENT = `{
  "id": "aud_…",
  "actor": { "type": "user", "id": "usr_…" },
  "via": { "type": "api_token", "id": "tok_…" },
  "action": "key.revoked",
  "target": { "key_id": "key_…" },
  "meta": null,
  "projectId": "prj_…",
  "at": "2026-11-28T10:15:00Z"
}`;

export default function ApiTokensPage() {
  return (
    <DocPage href="/docs/api-tokens" toc={TOC}>
      <p>
        An API token lets a script, a CI job, the <A href="/docs/cli">CLI</A> or
        an AI agent manage your organisation without a person signed in. Use one
        with the <A href="/docs/rest-api">REST API</A> or the{" "}
        <A href="/docs/mcp">MCP server</A>.
      </p>

      <Section id="what" title="What a token is">
        <p>
          A token is a secret that starts with <C>sbp_</C> followed by 43
          letters, digits, <C>-</C> or <C>_</C>. It belongs to one organisation
          and acts for the person who created it.
        </p>
        <Ul>
          <li>
            <strong>It sees one organisation.</strong> Asking for any other
            organisation gets <C>404 not_found</C>, the same answer as for one
            that does not exist.
          </li>
          <li>
            <strong>
              It can do only what its scopes allow and its creator can do today.
            </strong>{" "}
            A token never acts as an owner: the most it can have is the admin
            role. If its creator is demoted, the token is demoted with them. If
            its creator is removed from the organisation, their tokens are
            revoked.
          </li>
          <li>
            <strong>It is shown once.</strong> Showbug stores only a SHA-256
            hash of the token, so nobody, including Showbug, can show it again.
          </li>
          <li>
            <strong>It is not a sign-in.</strong> It cannot open the dashboard,
            and it cannot create or revoke tokens. See{" "}
            <A href="#session-only">why</A>.
          </li>
        </Ul>
        <Callout title="A token is not a project key">
          <p>
            Project keys (<C>pk_…</C>) are public: they sit in your page’s
            script tag. An API token is a secret that manages your account.
            Never put one in a web page. See{" "}
            <A href="/docs/api-keys">API keys and security</A> for project keys.
          </p>
        </Callout>
      </Section>

      <Section id="create" title="Creating a token">
        <Ol>
          <li>
            Sign in to the dashboard as an owner or admin of the organisation.
          </li>
          <li>
            Open <strong>Settings → API tokens</strong> (the address ends in{" "}
            <C>/settings/tokens</C>).
          </li>
          <li>
            Name the token after what will use it, such as “GitHub Actions
            deploy” (up to 80 characters). Choose its{" "}
            <A href="#scopes">scopes</A> and{" "}
            <A href="#expiry">how long it lasts</A>.
          </li>
          <li>
            Copy the token when it appears. It is shown once, so put it in your
            secret store straight away.
          </li>
        </Ol>
        <p>
          An organisation can have up to 50 active tokens. Past that, creating
          one fails until you revoke another.
        </p>
        <p>Check that the token works:</p>
        <CodeBlock code={CHECK} />
        <CodeBlock code={ME} />
        <p>
          The answer names the token’s organisation. Its id is the{" "}
          <C>{"{org_id}"}</C> in the other paths, as shown on the{" "}
          <A href="/docs/rest-api">REST API</A> page.
        </p>
      </Section>

      <Section id="browser-login" title="Sign in from the CLI">
        <p>
          The <A href="/docs/cli">CLI</A> can make its own token, so nothing is
          copied or pasted. It asks you to approve in the browser, the way many
          command-line tools sign in.
        </p>
        <Ol>
          <li>
            Run <C>showbug login</C>. It prints a short code such as{" "}
            <C>BCDF-GHJK</C> and opens <C>/device</C> in your browser. Add{" "}
            <C>--no-browser</C> to open the page yourself, on a server for
            example.
          </li>
          <li>
            Sign in to the dashboard if you are not already. The page says which
            tool is asking and what it will be able to do, and shows the code:
            check that it matches your terminal.
          </li>
          <li>
            Choose the organisation and select <strong>Approve</strong>. Only an
            owner or admin of an organisation can approve for it, the same rule
            as making a token by hand.
          </li>
          <li>
            The terminal collects the token once and saves it. The page tells
            you to return to your terminal.
          </li>
        </Ol>
        <CodeBlock code={BROWSER_LOGIN} />
        <Ul>
          <li>
            <strong>It is read-only unless it asks for more.</strong> Without{" "}
            <C>--scopes</C> the token can view everything and change nothing.
            When a tool asks for write scopes, the approval page lists them in
            words before you approve.
          </li>
          <li>
            <strong>It is an ordinary token.</strong> It is listed under{" "}
            <strong>Settings → API tokens</strong> as “showbug CLI … (browser
            login)”, expires after 30 days, acts with your role (never above
            admin) and can be revoked at any time. The audit log records{" "}
            <C>token.created</C> with <C>via</C> set to <C>device_login</C> and
            the tool’s name.
          </li>
          <li>
            <strong>A code works for ten minutes, and once.</strong> If it
            expires, or you select Deny, run <C>showbug login</C> again. Only
            approve a code that your own terminal is showing.
          </li>
          <li>
            <strong>A token cannot approve a sign-in.</strong> It takes a person
            signed in to the dashboard. For CI, where nobody can approve, create
            a token by hand and set <C>SHOWBUG_TOKEN</C>.
          </li>
        </Ul>
      </Section>

      <Section id="scopes" title="Scopes">
        <p>
          A scope is a resource and an action, such as <C>projects:write</C>.
          Choose at least one. <C>write</C> includes <C>read</C> of the same
          resource, so you never need both.
        </p>
        <RefTable
          head={["Scope", "Allows"]}
          rows={SCOPES.map(([scope, allows]) => [
            <C key="s">{scope}</C>,
            allows,
          ])}
        />
        <p>
          Scopes only narrow a token; they never widen it. A token made by an
          admin with <C>members:write</C> can change the roles of people who are
          not owners, and nobody else’s. A call that needs a scope the token
          lacks is refused with <C>403 insufficient_scope</C>.
        </p>
        <p>Scopes for some common jobs:</p>
        <RefTable
          head={["Job", "Scopes"]}
          rows={JOBS.map(([job, scopes]) => [job, <C key="s">{scopes}</C>])}
        />
        <p>
          Which scope each endpoint needs is listed in the{" "}
          <A href="/docs/rest-api#reference">endpoint reference</A>. A few
          actions have no scope because a token can never do them; see{" "}
          <A href="#session-only">Why only a signed-in admin can create one</A>.
        </p>
      </Section>

      <Section id="expiry" title="Expiry">
        <p>
          Every token expires. You choose between 1 and 365 days when you create
          it; the default is 30. The expiry cannot be changed afterwards.
        </p>
        <p>
          After the expiry the token answers <C>401 unauthenticated</C>, exactly
          like a revoked or unknown token, and shows as <strong>expired</strong>{" "}
          in the list. Create a new token to carry on.
        </p>
      </Section>

      <Section id="revoke" title="Revoking and rotating">
        <p>
          Revoke a token from <strong>Settings → API tokens</strong>. It stops
          working at once and cannot be restored. Revoking one that is already
          revoked changes nothing. Removing a person from the organisation
          revokes the tokens they made.
        </p>
        <p>
          A token’s scopes and expiry cannot be edited, so you rotate by
          replacing it:
        </p>
        <Ol>
          <li>Create a new token with the same scopes.</li>
          <li>
            Give it to the job that used the old one, and run the job once.
          </li>
          <li>When the old token’s last used time stops moving, revoke it.</li>
        </Ol>
      </Section>

      <Section id="activity" title="Last used and the audit log">
        <p>
          Each token in the list shows its name, its scopes, the last four
          characters of the secret (to tell tokens apart), its status (active,
          expired or revoked), when it expires and when it was last used. The
          last used time is updated at most once a minute, so it can be up to a
          minute behind. A token that has never been used has no time.
        </p>
        <p>
          Every change a token makes is written to the organisation’s audit log,
          like a change made in the dashboard. The event names the person who
          created the token as the actor and adds <C>via</C> to say a token made
          the change:
        </p>
        <CodeBlock code={AUDIT_EVENT} />
        <p>
          Events made in the dashboard have <C>via</C> set to <C>null</C>.
          Creating and revoking tokens is logged too, as <C>token.created</C>{" "}
          and <C>token.revoked</C>. Admins read the log under{" "}
          <strong>Settings</strong>, or with an <C>audit:read</C> token. To see
          everything one token did, filter the events on <C>via.id</C>.
        </p>
      </Section>

      <Section
        id="session-only"
        title="Why only a signed-in admin can create one"
      >
        <p>
          Only a person signed in to the dashboard, as an owner or admin, can
          create, list or revoke tokens. A token cannot do any of these: the API
          answers <C>403 session_required</C>. There are two reasons.
        </p>
        <Ul>
          <li>
            A token that could create tokens could copy itself. If it leaked,
            its expiry and revocation would no longer stop whoever held it.
          </li>
          <li>
            Every token traces back to a named person. Their role limits what
            the token can do, and the audit log names them.
          </li>
        </Ul>
        <p>
          Creating an organisation is also for signed-in people only, because a
          token belongs to one organisation and cannot make another.
        </p>
      </Section>

      <Section id="rate-limits" title="Rate limits">
        <p>
          Each token may make 120 requests a minute. The limit is per token, not
          per organisation, so a busy integration does not use up another’s
          allowance. A token can burst up to 120 requests at once; the allowance
          then refills steadily.
        </p>
        <p>Answers to a token carry these headers:</p>
        <RefTable
          head={["Header", "Meaning"]}
          rows={[
            [<C key="h">RateLimit-Limit</C>, "Requests allowed a minute: 120."],
            [
              <C key="h">RateLimit-Remaining</C>,
              "Requests left in the allowance right now.",
            ],
            [
              <C key="h">RateLimit-Reset</C>,
              "Seconds until the allowance is full again.",
            ],
            [
              <C key="h">Retry-After</C>,
              "Only on a 429: seconds to wait before the next request.",
            ],
          ]}
        />
        <p>
          Over the limit the API answers <C>429</C> with the code{" "}
          <C>rate_limited</C>. See{" "}
          <A href="/docs/rest-api#rate-limits">Rate limits</A> in the REST API
          page for how to handle it.
        </p>
      </Section>

      <Section id="practice" title="Good practice">
        <Ul>
          <li>
            <strong>Keep tokens in a secret store.</strong> Use your CI’s
            secrets, your cloud’s secrets manager or a password manager. Do not
            put a token in source code, a committed <C>.env</C> file, a ticket
            or a chat. Give a job its token as the environment variable{" "}
            <C>SHOWBUG_TOKEN</C>, which the <A href="/docs/cli">CLI</A> and the{" "}
            <A href="/docs/mcp">MCP bridge</A> both read.
          </li>
          <li>
            <strong>Grant the fewest scopes.</strong> A token with only read
            scopes cannot change anything, so it is safe to give to an agent
            that is exploring. Add write scopes only for the job that needs
            them.
          </li>
          <li>
            <strong>Choose a short expiry.</strong> Use the shortest that fits:
            a few days for a one-off task or an agent session, the 30-day
            default for routine automation. Put the renewal in a calendar, as an
            expired token shows up as <C>401</C> errors.
          </li>
          <li>
            <strong>Use one token per integration.</strong> Name it after what
            uses it. You can revoke one without breaking the others, and the
            audit log shows which one acted.
          </li>
          <li>
            <strong>Revoke what you do not use.</strong> A token whose last used
            time is long ago is a risk with no benefit.
          </li>
          <li>
            <strong>If a token leaks, revoke it first.</strong> Then create a
            replacement and read the audit log for events with the old token’s
            id in <C>via</C>.
          </li>
        </Ul>
      </Section>
    </DocPage>
  );
}
