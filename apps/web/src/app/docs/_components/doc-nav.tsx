"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/cn";
import { DOC_SECTIONS } from "../_lib/pages";

/** The docs' section list, with the current page marked. Used in the sidebar and the mobile menu. */
export function DocNav() {
  const pathname = usePathname();
  return (
    <nav aria-label="Docs" className="space-y-7 text-body">
      {DOC_SECTIONS.map((section) => (
        <div key={section.title}>
          <p className="mb-2 px-3 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            {section.title}
          </p>
          <ul className="space-y-0.5">
            {section.pages.map((page) => {
              const current = pathname === page.href;
              return (
                <li key={page.href}>
                  <Link
                    href={page.href}
                    aria-current={current ? "page" : undefined}
                    className={cn(
                      "block rounded-md px-3 py-1.5 outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/60",
                      current
                        ? "bg-muted font-semibold text-primary"
                        : "text-foreground/85",
                    )}
                  >
                    {page.title}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

/** Below the large breakpoint the sidebar folds into a menu; it closes on navigation. */
export function MobileDocNav() {
  const pathname = usePathname();
  return (
    <details
      key={pathname}
      className="rounded-md border border-border bg-card lg:hidden"
    >
      <summary className="cursor-pointer px-4 py-3 font-medium">
        Docs menu
      </summary>
      <div className="border-t border-border p-3">
        <DocNav />
      </div>
    </details>
  );
}
