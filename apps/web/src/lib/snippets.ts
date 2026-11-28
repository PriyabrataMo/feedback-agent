/** The install code shown on a project page and in the public guide. */
export type SnippetTab = "html" | "next" | "react";

export function snippets(loaderUrl: string, apiUrl: string, publicKey: string) {
  return {
    html: `<script
  src="${loaderUrl}"
  data-key="${publicKey}"
  data-api="${apiUrl}"
  async
></script>`,
    next: `// app/layout.tsx
import Script from "next/script";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        {children}
        <Script
          src="${loaderUrl}"
          data-key="${publicKey}"
          data-api="${apiUrl}"
          strategy="afterInteractive"
        />
      </body>
    </html>
  );
}`,
    react: `// showbug.tsx — render <Showbug /> once, near the root of your app.
import { useEffect } from "react";

type ShowbugUser = { userId?: string; accountId?: string; plan?: string };

export function Showbug({ user }: { user?: ShowbugUser }) {
  useEffect(() => {
    if (document.querySelector("script[data-showbug]")) return;
    const script = document.createElement("script");
    script.src = "${loaderUrl}";
    script.async = true;
    script.dataset.showbug = "";
    script.dataset.key = "${publicKey}";
    script.dataset.api = "${apiUrl}";
    document.body.appendChild(script);
  }, []);

  useEffect(() => {
    // Runs without a user too, so a sign-out clears the one the widget remembers.
    const identify = () => (window as any).Showbug?.identify(user ?? {});
    identify();
    const script = document.querySelector("script[data-showbug]");
    script?.addEventListener("load", identify);
    return () => script?.removeEventListener("load", identify);
  }, [user?.userId, user?.accountId, user?.plan]);

  return null;
}`,
  } satisfies Record<SnippetTab, string>;
}
