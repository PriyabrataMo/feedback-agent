import { SiteFooter, SiteHeader } from "@/components/landing/site-chrome";

// Every page here is fully prerendered; unknown slugs wait for the render, so notFound() sends a real 404.
export const ensureStatic = "navigation";

/** Blog, comparison and use-case pages: the landing page's look, header and footer. */
export default function ContentLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="sb-page min-h-screen overflow-x-clip bg-sb-paper text-sb-ink">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-sb-ink focus:px-4 focus:py-2 focus:text-sb-paper"
      >
        Skip to content
      </a>
      <SiteHeader />
      <main id="main">{children}</main>
      <SiteFooter />
    </div>
  );
}
