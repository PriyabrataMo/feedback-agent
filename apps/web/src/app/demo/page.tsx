import { connection } from "next/server";
import { Suspense } from "react";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { publicApiUrl } from "@/lib/server/data";
import { DemoFlow } from "./demo-flow";
import { Northwind } from "./northwind";

export const metadata = {
  title: "Live demo: Northwind Billing (Showbug)",
  description:
    "Break something in a sample billing app, report it out loud, and see the bug report Showbug writes.",
  robots: { index: false, follow: false, noarchive: true },
};

/**
 * The public no-signup demo (docs/public-demo.md): a sample app with planted bugs that embeds the widget the way a
 * customer would, behind a consent gate, and shows the visitor the report it made.
 */
export default function DemoPage() {
  return (
    <div className="sb-app min-h-screen bg-background text-foreground">
      <main className="mx-auto max-w-5xl space-y-6 px-5 py-8 md:px-8">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="font-mono text-xs uppercase tracking-wider text-muted-foreground">
              Showbug live demo
            </p>
            <h1 className="mt-1 text-2xl font-semibold">
              A sample app with a few bugs in it
            </h1>
            <p className="mt-2 max-w-2xl text-muted-foreground">
              Northwind Billing stands in for your product, with Showbug&apos;s
              widget embedded. Break something, then report it the way your
              customers would.
            </p>
          </div>
          <ThemeToggle />
        </div>
        <Suspense>
          <Flow />
        </Suspense>
        <Northwind />
      </main>
    </div>
  );
}

/**
 * Read at run time, so one build serves every environment. The key is DEMO_PUBLIC_KEY; src/proxy.ts answers 404 for
 * /demo when production has none.
 */
async function Flow() {
  await connection();
  const opt = (name: string) => process.env[name]?.trim() || undefined;
  return (
    <DemoFlow
      publicKey={opt("DEMO_PUBLIC_KEY") ?? "pk_dev_demo"}
      apiUrl={publicApiUrl()}
      turnstileSiteKey={opt("TURNSTILE_SITE_KEY")}
      videoUrl={opt("DEMO_VIDEO_URL")}
      repoUrl={opt("DEMO_REPO_URL")}
    />
  );
}
