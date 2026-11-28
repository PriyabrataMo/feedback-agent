"use client";

import { useEffect } from "react";

/** Puts the page's own name in the browser tab ("<name> · Showbug"); Next only knows the route's generic one. */
export function useDocumentTitle(title: string | null | undefined) {
  useEffect(() => {
    if (title) document.title = `${title} · Showbug`;
  }, [title]);
}
