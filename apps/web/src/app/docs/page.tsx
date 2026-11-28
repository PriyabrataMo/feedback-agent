import type { Metadata } from "next";
import Link from "next/link";
import { connection } from "next/server";
import { Suspense } from "react";
import { Brand } from "@/components/app/brand";
import { CodeBlock } from "@/components/app/copy";
import { LinkButton } from "@/components/app/link-button";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { publicApiUrl, publicOrigin } from "@/lib/server/data";
import { snippets } from "@/lib/snippets";

export const metadata: Metadata = {
  title: "Install guide",
  description:
    "Add the Showbug bug-report widget to your site: create a project, paste one script tag, identify your users.",
  alternates: { canonical: "/docs" },
};

const SECTIONS = [
  ["quick-start", "Quick start"],
  ["frameworks", "Next.js and React"],
  ["identify", "Identify your users"],
  ["privacy", "Hide sensitive content"],
  ["requirements", "What your users need"],
  ["csp", "Content Security Policy"],
  ["limits", "Limits and pausing"],
  ["troubleshooting", "Troubleshooting"],
] as const;

function Heading({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <h2
      id={id}
      className="scroll-mt-24 font-display text-xl font-bold tracking-tight"
    >
      {children}
    </h2>
  );
}

const C = ({ children }: { children: React.ReactNode }) => (
  <code className="sb-code rounded bg-muted px-1 py-0.5">{children}</code>
);

export default function DocsPage() {
  return (
    <Suspense>
      <Docs />
    </Suspense>
  );
}

// Rendered per request: the loader and API origins differ per environment and are only known at run time.
async function Docs() {
  await connection();
  const origin = await publicOrigin();
  const apiUrl = publicApiUrl();
  const code = snippets(`${origin}/sdk/loader.js`, apiUrl, "pk_live_your_key");

  return (
    <div className="sb-app min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-3 md:px-8">
          <div className="flex items-center gap-3">
            <Brand />
            <span className="text-sm text-muted-foreground">Install guide</span>
          </div>
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <LinkButton href="/dashboard" size="sm">
              Dashboard
            </LinkButton>
          </div>
        </div>
      </header>

      <div className="mx-auto flex max-w-6xl gap-12 px-5 py-10 md:px-8">
        <nav
          aria-label="On this page"
          className="sticky top-24 hidden h-fit w-52 shrink-0 text-sm lg:block"
        >
          <p className="mb-3 font-medium">On this page</p>
          <ul className="space-y-2 text-muted-foreground">
            {SECTIONS.map(([id, label]) => (
              <li key={id}>
                <a className="hover:text-foreground" href={`#${id}`}>
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <main className="min-w-0 max-w-3xl flex-1 space-y-12 text-[15px] leading-7">
          <div className="space-y-3">
            <h1 className="font-display text-3xl font-bold tracking-tight">
              Add Showbug to your site
            </h1>
            <p className="text-muted-foreground">
              Showbug adds a “Report a problem” button to your product. When
              someone clicks it, they share their tab, talk through the problem
              with a voice agent, and you get the recording, the transcript and
              what the page was doing. Installing it is one script tag.
            </p>
          </div>

          <section className="space-y-4">
            <Heading id="quick-start">Quick start</Heading>
            <ol className="list-decimal space-y-3 pl-5">
              <li>
                <Link className="underline underline-offset-2" href="/login">
                  Sign in
                </Link>{" "}
                with Google and create an organisation.
              </li>
              <li>
                Create a project. Add every origin the widget will run on, for
                example <C>https://app.example.com</C>. Add{" "}
                <C>http://localhost:3000</C> too if you want to test locally. A
                key only works from origins on this list.
              </li>
              <li>
                Copy the snippet from the project page (it has your key filled
                in) and paste it before <C>&lt;/body&gt;</C> on every page where
                people should be able to report a problem:
              </li>
            </ol>
            <CodeBlock code={code.html} />
            <p>
              Reload your site. A “Report a problem” button appears in the
              bottom-right corner. Record a test report; it shows up under
              Sessions in the dashboard when you end it.
            </p>
            <p className="text-sm text-muted-foreground">
              The script is about 9 KB and does not record anything by itself.
              The recorder only downloads after a click. <C>data-api</C> is
              where reports are sent; keep the value from your project page.
            </p>
          </section>

          <section className="space-y-4">
            <Heading id="frameworks">Next.js and React</Heading>
            <p>
              In Next.js, load the same script from the root layout so it is on
              every route:
            </p>
            <CodeBlock code={code.next} />
            <p>
              In any other React app, this small component does the same and
              keeps the signed-in user in sync. Copy it into your project; it
              has no dependencies:
            </p>
            <CodeBlock code={code.react} />
            <p className="text-sm text-muted-foreground">
              Load the script once. The widget lives outside your React tree, in
              its own shadow root, so your styles do not affect it and it
              survives client-side navigation.
            </p>
          </section>

          <section className="space-y-4">
            <Heading id="identify">Identify your users</Heading>
            <p>
              Tell Showbug who is signed in and each report carries that with
              it. Call it after the script has loaded and again when the user
              changes. All three fields are optional strings.
            </p>
            <CodeBlock
              code={`window.Showbug?.identify({
  userId: "u_123",     // your id for the person
  accountId: "acme",   // the customer account they belong to
  plan: "pro",
});`}
            />
            <p className="text-sm text-muted-foreground">
              Send ids, not names or email addresses, unless you want them
              stored with the report. Values are cut at 200 characters.
            </p>
          </section>

          <section className="space-y-4">
            <Heading id="privacy">Hide sensitive content</Heading>
            <p>
              Mark anything that should not be captured in the page replay with{" "}
              <C>data-private</C>:
            </p>
            <CodeBlock
              code={`<div data-private>
  Card ending 4242
</div>`}
            />
            <ul className="list-disc space-y-2 pl-5">
              <li>
                Marked elements are left out of the page replay. Password fields
                are always left out.
              </li>
              <li>
                <strong>The tab video is a real screen recording.</strong>{" "}
                <C>data-private</C> does not blur it. If a page shows data that
                must never be recorded, do not load the widget on that page.
              </li>
              <li>
                Network diagnostics keep the method, the address without its
                query string, the status and the timing. Headers and bodies are
                never collected.
              </li>
            </ul>
          </section>

          <section className="space-y-4">
            <Heading id="requirements">What your users need</Heading>
            <ul className="list-disc space-y-2 pl-5">
              <li>
                Chrome on a desktop computer. Other browsers are not supported
                yet.
              </li>
              <li>
                A page served over HTTPS (or <C>localhost</C> while you
                develop).
              </li>
              <li>
                To allow tab sharing and the microphone when the browser asks.
                Nothing is recorded before that.
              </li>
            </ul>
          </section>

          <section className="space-y-4">
            <Heading id="csp">Content Security Policy</Heading>
            <p>
              If your site sends a Content Security Policy, allow these. Sites
              without one need no change.
            </p>
            <CodeBlock
              code={`script-src   ${origin}
connect-src  ${apiUrl} https://api.openai.com
style-src    'unsafe-inline'`}
            />
            <ul className="list-disc space-y-2 pl-5">
              <li>
                <C>connect-src</C> also needs your storage bucket host if your
                Showbug workspace stores recordings in S3.
              </li>
              <li>
                A <C>Permissions-Policy</C> header must not deny{" "}
                <C>display-capture</C> or <C>microphone</C>.
              </li>
              <li>Trusted Types enforcement is not supported.</li>
            </ul>
            <p className="text-sm text-muted-foreground">
              This list is derived from what the widget does and has not been
              tested against every policy. Ship it as{" "}
              <C>Content-Security-Policy-Report-Only</C> first and watch for
              violations.
            </p>
          </section>

          <section className="space-y-4">
            <Heading id="limits">Limits and pausing</Heading>
            <p>
              Each project has limits you can change in its settings: the
              longest a recording may run (default 3 minutes), and how many
              reports it accepts per hour, per month and per visitor. When a
              limit is reached the widget tells the person to try again later.
            </p>
            <p>
              Pausing a project stops new reports without touching your site.
              Revoking a key does the same for that key; it can take up to 30
              seconds to take effect.
            </p>
          </section>

          <section className="space-y-4">
            <Heading id="troubleshooting">Troubleshooting</Heading>
            <dl className="space-y-4">
              <div>
                <dt className="font-medium">The button does not appear</dt>
                <dd className="text-muted-foreground">
                  Open the browser console. “missing data-key” means the script
                  tag has no <C>data-key</C>. A blocked script means your CSP
                  needs the <C>script-src</C> entry above.
                </dd>
              </div>
              <div>
                <dt className="font-medium">
                  The button appears but a report will not start
                </dt>
                <dd className="text-muted-foreground">
                  Check that the page’s exact origin (scheme, host and port) is
                  in the project’s allowed origins, that the key is active and
                  that the project is not paused.
                </dd>
              </div>
              <div>
                <dt className="font-medium">“Try again later”</dt>
                <dd className="text-muted-foreground">
                  The project reached one of its limits. Raise it in the
                  project’s settings.
                </dd>
              </div>
            </dl>
          </section>
        </main>
      </div>
    </div>
  );
}
