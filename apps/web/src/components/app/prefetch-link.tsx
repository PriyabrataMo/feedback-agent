"use client";

import Link from "next/link";
import { usePrefetchHref } from "@/lib/query/hooks";

/**
 * A link that also warms the data of the page it points at, as soon as the pointer or focus reaches it (or a
 * finger lands), so the click opens the page from the cache.
 */
export function PrefetchLink({
  href,
  onMouseEnter,
  onFocus,
  onTouchStart,
  ...props
}: React.ComponentProps<typeof Link>) {
  const warm = usePrefetchHref();
  const go = () => typeof href === "string" && warm(href);
  return (
    <Link
      href={href}
      onMouseEnter={(event) => {
        go();
        onMouseEnter?.(event);
      }}
      onFocus={(event) => {
        go();
        onFocus?.(event);
      }}
      onTouchStart={(event) => {
        go();
        onTouchStart?.(event);
      }}
      {...props}
    />
  );
}
