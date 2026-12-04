import { Suspense } from "react";
import { Brand } from "@/components/app/brand";
import { DemoCta } from "@/components/landing/demo-cta";
import { LinkButton } from "@/components/app/link-button";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { DocNav, MobileDocNav } from "./_components/doc-nav";

export default function DocsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="sb-app min-h-screen bg-background text-foreground">
      <a
        href="#docs-main"
        className="sr-only z-50 rounded-md bg-background px-3 py-2 focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-5 py-3 md:px-8">
          <div className="flex items-center gap-3">
            <Brand href="/dashboard" />
            <span aria-hidden="true" className="text-border">
              /
            </span>
            <span className="font-medium">Docs</span>
          </div>
          <div className="flex items-center gap-2">
            <Suspense>
              <DemoCta className="rounded-md px-2 py-1 text-sm font-medium underline-offset-4 hover:underline" />
            </Suspense>
            <ThemeToggle />
            <LinkButton href="/dashboard" size="sm">
              Dashboard
            </LinkButton>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl gap-10 px-5 py-8 md:px-8 lg:flex lg:py-12">
        <aside className="hidden w-60 shrink-0 lg:block">
          <div className="sticky top-24 max-h-[calc(100vh-7rem)] overflow-y-auto pb-8">
            <DocNav />
          </div>
        </aside>
        <div className="mb-8 lg:hidden">
          <MobileDocNav />
        </div>
        <main id="docs-main" className="min-w-0 flex-1">
          {children}
        </main>
      </div>
    </div>
  );
}
