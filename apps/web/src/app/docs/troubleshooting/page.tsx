import { DocPage } from "../_components/doc-page";
import { A, C, Ol, RefTable, Section, Ul } from "../_components/prose";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/troubleshooting");

const TOC = [
  ["no-button", "The button does not appear"],
  ["cors", "CORS errors"],
  ["messages", "Messages in the widget"],
  ["no-reports", "Reports do not arrive"],
  ["mic", "Microphone and tab sharing"],
  ["incomplete", "A session is incomplete"],
  ["tickets", "No ticket in Linear or GitHub"],
  ["webhooks", "Webhook deliveries fail"],
  ["slack", "Nothing arrives in Slack"],
  ["emails", "Notification emails do not arrive"],
  ["sign-in", "Sign-in and invites"],
] as const;

function Problem({
  title,
  children,
}: {
  title: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-2 rounded-md border border-border p-4">
      <h3 className="font-semibold">{title}</h3>
      <div className="space-y-2 text-base leading-7">{children}</div>
    </div>
  );
}

export default function TroubleshootingPage() {
  return (
    <DocPage href="/docs/troubleshooting" toc={TOC}>
      <p>
        Start with the browser console (F12, then Console). The widget’s own
        messages begin with <C>[showbug]</C>.
      </p>

      <Section id="no-button" title="The button does not appear">
        <Problem
          title={<>Console: “[showbug] missing data-key on the script tag”</>}
        >
          <p>
            The script tag has no <C>data-key</C>. Copy the snippet again from
            the project page.
          </p>
        </Problem>
        <Problem
          title={
            <>
              Console: “[showbug] The report button is hidden: recording needs
              HTTPS…”
            </>
          }
        >
          <p>
            The page cannot record a report, so the button is hidden on purpose.
            The page must be served over HTTPS (or <C>localhost</C>), in a
            desktop browser that can share a tab. Phones and tablets are not
            supported.
          </p>
        </Problem>
        <Problem title="No message at all">
          <Ul>
            <li>
              Check the Network tab for <C>loader.js</C>. If it is blocked, your
              Content Security Policy needs the <C>script-src</C> entry from{" "}
              <A href="/docs/install#csp">Install</A>, or a browser extension
              (such as an ad blocker) is blocking it.
            </li>
            <li>Check that the snippet is on this page, not only on others.</li>
          </Ul>
        </Problem>
      </Section>

      <Section id="cors" title="CORS errors">
        <Problem
          title={
            <>
              Console: “blocked by CORS policy: No ‘Access-Control-Allow-Origin’
              header” on <C>/api/v1/sessions</C>
            </>
          }
        >
          <p>
            The server refused the request and, on purpose, did not say why to
            the page. The usual causes:
          </p>
          <Ol>
            <li>
              The page’s origin is not in the project’s allowed origins. Compare
              the exact scheme, host and port, including <C>www</C> and the dev
              port, with <C>location.origin</C> in the console.
            </li>
            <li>The key is wrong, revoked, or from another project.</li>
            <li>
              <C>data-api</C> does not match the value on the project page.
            </li>
          </Ol>
          <p>Changes to origins and keys take up to 30 seconds to apply.</p>
        </Problem>
        <Problem title="CORS or CSP errors on an amazonaws.com address">
          <p>
            The recording upload was blocked. Add the storage host to{" "}
            <C>connect-src</C> in your Content Security Policy (see{" "}
            <A href="/docs/install#csp">Install</A>).
          </p>
        </Problem>
        <Problem
          title={
            <>“Failed to fetch dynamically imported module … session.js”</>
          }
        >
          <p>
            The recorder could not load. Allow the loader’s origin in{" "}
            <C>script-src</C>.
          </p>
        </Problem>
      </Section>

      <Section id="messages" title="Messages in the widget">
        <Problem title="“Reporting is turned off on this site right now.”">
          <p>
            The key was revoked or the project is paused. Resume the project or
            use an active key. See{" "}
            <A href="/docs/api-keys">API keys and security</A>.
          </p>
        </Problem>
        <Problem title="“Too many reports right now. Try again in a few minutes.”">
          <p>
            The project reached its hourly or monthly limit. An admin can raise
            it on the project page. See <A href="/docs/limits">Limits</A>.
          </p>
        </Problem>
        <Problem title="“This site isn't allowed to send reports. The site owner can add it in Showbug.”">
          <p>
            The key is right, but this page’s origin is not in the project’s
            allowed origins. Add it on the project page. See{" "}
            <A href="/docs/api-keys">API keys and security</A>.
          </p>
        </Problem>
        <Problem title="“We couldn't reach Showbug from this page.”">
          <p>
            The request got no answer. Either the connection is down, or the
            browser stopped the request because no project allows this page’s
            origin (a typo in the domain, or <C>http</C> against <C>https</C>).
            Check the allowed origins first; the console shows a CORS error in
            that case, as in <A href="#cors">CORS errors</A>.
          </p>
        </Problem>
        <Problem title="“Something went wrong.”">
          <p>
            Usually an origin, CSP or network problem: check the console as in{" "}
            <A href="#cors">CORS errors</A>. It also appears if the voice
            service is briefly unavailable.
          </p>
        </Problem>
      </Section>

      <Section id="no-reports" title="Reports do not arrive">
        <p>
          The button works and the report ends, but nothing new is in{" "}
          <strong>Sessions</strong>. Check, in this order:
        </p>
        <Ol>
          <li>
            <strong>The filters.</strong> The list keeps its filters in the
            address. Choose <strong>Clear filters</strong> to see every session,
            or open the project’s <strong>View sessions</strong>.
          </li>
          <li>
            <strong>The project.</strong> A paused project refuses new reports:
            the widget says “Reporting is turned off on this site right now.”
            Resume it on the project page.
          </li>
          <li>
            <strong>The origin and the key.</strong> The page’s exact origin
            must be in the project’s allowed origins, and the snippet’s key must
            be one of its active keys. See <A href="#cors">CORS errors</A>.
          </li>
          <li>
            <strong>The limits.</strong> Every report started counts, finished
            or not. Testing it yourself, the limit per visitor address (10 an
            hour by default) is easy to reach. See{" "}
            <A href="/docs/limits">Limits</A>.
          </li>
        </Ol>
        <p>
          A report reaches the list as soon as it starts recording, with the
          status <strong>Recording</strong>. If it never appears, the widget was
          refused before it started: the console says why.
        </p>
      </Section>

      <Section id="mic" title="Microphone and tab sharing">
        <Problem title="“You didn't share the tab. Click Start recording and choose “This tab”.”">
          <p>
            The user cancelled the share dialog or did not pick a tab. Click
            Start recording again and choose <strong>This tab</strong>.
          </p>
        </Problem>
        <Problem title="“We couldn't start the screen share. Reload the page and try again.”">
          <p>
            The browser could not start sharing for another reason. Reload the
            page and try again.
          </p>
        </Problem>
        <Problem title="“Microphone is blocked. Click the icon at the left of the address bar, allow the microphone, then try again.”">
          <p>The user declined the microphone prompt, or blocked it earlier.</p>
          <Ul>
            <li>
              Chrome does not ask again once the microphone is blocked: click
              the icon to the left of the address, set{" "}
              <strong>Microphone</strong> to Allow, and try again.
            </li>
            <li>
              On macOS, also allow the browser under System Settings → Privacy
              &amp; Security → Microphone.
            </li>
          </Ul>
        </Problem>
        <Problem title="“No microphone was found. Connect one, then try again.”">
          <p>The computer has no microphone the browser can use.</p>
        </Problem>
        <Problem title="“The microphone is busy in another app. Close it there, then try again.”">
          <p>
            Another app holds the microphone, such as a video call. Close it
            there, then try again.
          </p>
        </Problem>
        <Problem title="“We couldn't use the microphone. Try again.”">
          <p>The browser refused the microphone for another reason.</p>
        </Problem>
        <Problem title="“Share this browser tab, not a window or your whole screen.”">
          <p>
            In the share dialog, pick the current tab. Windows and whole screens
            are refused because page masking cannot cover them.
          </p>
        </Problem>
        <Problem title="The prompts never appear">
          <p>
            Your site’s <C>Permissions-Policy</C> header may deny{" "}
            <C>microphone</C> or <C>display-capture</C>. If the widget runs
            inside an iframe, the iframe needs{" "}
            <C>allow=&quot;microphone; display-capture&quot;</C>.
          </p>
        </Problem>
      </Section>

      <Section id="incomplete" title="A session is incomplete">
        <Ul>
          <li>
            <strong>It ended early.</strong> Clicking the browser’s “Stop
            sharing”, a full page load, or reaching the time limit ends the
            report. What was recorded until then is kept.
          </li>
          <li>
            <strong>“Part of the recording could not be uploaded.”</strong> The
            connection dropped during the report. The rest of the session is
            still saved.
          </li>
          <li>
            <strong>No ticket.</strong> Check the ticket status on the session’s
            page; see <A href="/docs/sessions#ticket-status">Ticket status</A>.
          </li>
        </Ul>
      </Section>

      <Section id="tickets" title="No ticket in Linear or GitHub">
        <p>
          A session’s page says what happened to its ticket, and the project’s{" "}
          <strong>Integrations</strong> page lists every delivery with its
          error. Expand a row for the HTTP status and the raw message.
        </p>
        <Problem title="The ticket says No tracker">
          <p>
            No Linear or GitHub destination was set up for the project when the
            report ended. Add one on the project’s Integrations page, then
            choose <strong>Send to connected trackers</strong> on the session’s
            page to send that report too.
          </p>
        </Problem>
        <Problem title={<>“GitHub issue create: HTTP 403”</>}>
          <p>
            The token can read the repository but may not write issues.{" "}
            <C>Test connection</C> only reads the repository’s labels, so it
            passes while every report fails.
          </p>
          <Ul>
            <li>
              A fine-grained token needs <strong>Issues: Read and write</strong>
              , and the repository in its <strong>Repository access</strong>.
              Edit the token on GitHub (Settings → Developer settings), or make
              a new one and reconnect.
            </li>
            <li>
              With the GitHub App, check on GitHub that its installation
              includes the repository and that an owner accepted its Issues
              permission.
            </li>
            <li>
              Then choose <strong>Retry</strong> on the failed delivery.
            </li>
          </Ul>
          <p>
            A 403 from GitHub’s rate limit is not this: it is retried by itself.
          </p>
        </Problem>
        <Problem title={<>“GitHub issue create: HTTP 404” or “HTTP 410”</>}>
          <p>
            404: the repository was renamed or deleted, or the token cannot see
            it. 410: issues are turned off in the repository’s settings. Pick
            the repository again in the destination, or turn issues on.
          </p>
        </Problem>
        <Problem
          title={
            <>
              “Linear rejected the API key (HTTP 401)”, or a connection that
              reads Needs reconnecting
            </>
          }
        >
          <p>
            The provider refused the connection’s credentials: a Linear key was
            revoked, the Linear app was removed from the workspace, or a GitHub
            token expired or the App was uninstalled. Every destination using
            the connection stops and reads <C>Reconnect</C>, and reports wait.
            An admin reconnects it under Settings → Integrations; then retry the
            failed deliveries.
          </p>
        </Problem>
        <Problem title={<>“Linear error (HTTP 400): …”</>}>
          <p>
            Linear accepted the key but refused the issue, with its own reason
            after the colon: usually a team, label or Linear project that was
            archived or deleted, or one the key’s user cannot reach. Edit the
            destination and pick them again.
          </p>
        </Problem>
        <Problem title="Connecting fails">
          <RefTable
            head={["Message", "What to do"]}
            rows={[
              [
                "The provider rejected the credentials.",
                "The key or token is wrong, expired or revoked. Make a new one from the link in the dialog.",
              ],
              [
                "The provider could not be reached. Try again shortly.",
                "Linear or GitHub did not answer. Try again in a minute.",
              ],
              [
                "The GitHub App installation is waiting for an owner’s approval.",
                "An owner of the GitHub organisation must approve the install on GitHub first.",
              ],
              [
                "Linear sign-in is not configured on this server. / The GitHub App is not configured on this server.",
                "This server offers only the key or token method. Use that.",
              ],
            ]}
          />
        </Problem>
        <p>
          Failures that may pass (a timeout, a 5xx, a rate limit) are retried by
          themselves for many hours. See{" "}
          <A href="/docs/integrations#retries">Retries and limits</A>.
        </p>
      </Section>

      <Section id="webhooks" title="Webhook deliveries fail">
        <RefTable
          head={["In the delivery log", "Cause"]}
          rows={[
            [
              "The endpoint did not answer in time.",
              "No answer within 10 seconds. Answer 2xx at once and do the work afterwards.",
            ],
            [
              "Showbug could not reach the endpoint.",
              "DNS, TLS or the connection failed. The URL must be https and public.",
            ],
            [
              "The endpoint answered with an error (HTTP …).",
              "Your endpoint refused it. A 4xx other than 408, 425 or 429 stops after 3 tries; a 3xx is not followed.",
            ],
          ]}
        />
        <p>
          <strong>Your endpoint rejects the signature.</strong> Sign the raw
          bytes you received, not re-serialised JSON; use the newest secret
          after a rotation (both are sent for 24 hours); and keep your server’s
          clock right, as a timestamp over 5 minutes old should be refused. See{" "}
          <A href="/docs/integrations#verify">Verifying the signature</A>.
        </p>
        <p>
          <strong>Adding the webhook fails.</strong> The URL must use https and
          resolve only to public addresses: <C>localhost</C> and private
          networks are refused. To test locally, use a tunnel.
        </p>
      </Section>

      <Section id="slack" title="Nothing arrives in Slack">
        <p>
          Choose <C>Send test message</C> on the Slack destination first: it
          posts to the channel at once and says why if it cannot. Then look at
          the project’s delivery log.
        </p>
        <RefTable
          head={["In the delivery log", "Cause"]}
          rows={[
            [
              "Slack no longer accepts this webhook: add the channel again with a new URL.",
              "Slack answered no_service or channel_is_archived: the app or the webhook was removed, or the channel was archived. Make a new incoming webhook and paste it under Replace the webhook URL.",
            ],
            [
              "Slack answered with an error (HTTP …).",
              "Slack refused the post, for example because the workspace no longer allows the app to post there. A 4xx other than 408, 425 or 429 stops after 3 tries; expand the row for Slack’s own reason.",
            ],
            [
              "Showbug could not reach Slack.",
              "A timeout or network error. It is retried by itself.",
            ],
            [
              "Not posted: below this channel's minimum severity.",
              "Not a failure. The channel takes only high and critical reports; change it to Every report on the card.",
            ],
          ]}
        />
        <p>
          <strong>Adding Slack fails.</strong> The URL must be a Slack incoming
          webhook: https, on <C>hooks.slack.com</C> (or{" "}
          <C>hooks.slack-gov.com</C>), like{" "}
          <C>https://hooks.slack.com/services/…</C>. A link to a channel, a bot
          token or an app’s page is not one. See{" "}
          <A href="/docs/integrations#slack">Slack</A>.
        </p>
        <p>
          <strong>A report is missing but others arrive.</strong> Slack gets a
          report once its summary is written, like Linear and GitHub. For a
          report that ended before the channel was added, an admin can choose{" "}
          <strong>Retry ticket</strong> or{" "}
          <strong>Send to connected trackers</strong> on the session’s page,
          which sends it to every destination it never went to.
        </p>
      </Section>

      <Section id="emails" title="Notification emails do not arrive">
        <Ul>
          <li>
            Open <strong>Settings</strong> → <strong>Notifications</strong>. It
            shows the address the emails go to and your switches for this
            organisation. A new report emails you only if it is high or
            critical, unless <strong>Every new report</strong> is on.
          </li>
          <li>
            A report email goes out once the report’s summary is written, so a
            report that gets no summary sends none.
          </li>
          <li>
            Emails about integrations that stop delivering go only to owners and
            admins, at most once a day per destination, and never for a test.
          </li>
          <li>
            A mention emails the people it names, not its author, and an edit
            emails only people it names for the first time.
          </li>
          <li>
            Each person gets at most 20 notification emails an hour; the rest in
            that hour are skipped. With many reports, turn{" "}
            <strong>Every new report</strong> off, or post them to{" "}
            <A href="/docs/integrations#slack">Slack</A> instead.
          </li>
          <li>Look in spam, and for a filter on “Showbug”.</li>
        </Ul>
      </Section>

      <Section id="sign-in" title="Sign-in and invites">
        <RefTable
          head={["Message", "What to do"]}
          rows={[
            [
              "The sign-in attempt expired or was opened in another browser. Try again.",
              "Start the sign-in again in the same browser, within a few minutes.",
            ],
            [
              "That email or password is not right.",
              "The demo account’s email or password. Check them with whoever gave you the account.",
            ],
            [
              "This invite was sent to a different email address. Sign in with that account.",
              "Sign out, then open the link again and sign in with the address the invite was sent to.",
            ],
            [
              "It may have expired, been revoked or already been used.",
              "An invite link works once, for 7 days. Ask an admin to resend it.",
            ],
          ]}
        />
        <p>
          <strong>The invite email does not arrive.</strong> Look in spam first.
          On the Members page the invite reads Sent, Failed or Accepted; an
          admin can choose Resend (or Retry), at most once a minute and five
          times an hour per address, or copy the link and send it another way.
          See <A href="/docs/team#invite">Team</A>.
        </p>
      </Section>
    </DocPage>
  );
}
