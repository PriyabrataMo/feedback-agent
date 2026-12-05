"use client";

import { useEffect, useState } from "react";
import { cn } from "@/lib/cn";

export type Toc = readonly (readonly [id: string, label: string])[];

/** The page's sections, with the one being read highlighted. */
export function OnThisPage({ items }: { items: Toc }) {
  const [active, setActive] = useState(items[0]?.[0]);

  useEffect(() => {
    const visible = new Set<string>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) visible.add(e.target.id);
          else visible.delete(e.target.id);
        }
        const first = items.find(([id]) => visible.has(id));
        if (first) setActive(first[0]);
      },
      { rootMargin: "-96px 0px -60% 0px" },
    );
    for (const [id] of items) {
      const el = document.getElementById(id);
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, [items]);

  return (
    <nav aria-label="On this page" className="text-sm">
      <p className="mb-3 font-semibold">On this page</p>
      <ul className="space-y-1 border-l border-border">
        {items.map(([id, label]) => (
          <li key={id}>
            <a
              href={`#${id}`}
              aria-current={active === id ? "location" : undefined}
              className={cn(
                "-ml-px block border-l-2 py-1 pl-3 outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/60",
                active === id
                  ? "border-primary font-medium text-foreground"
                  : "border-transparent text-muted-foreground",
              )}
            >
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
