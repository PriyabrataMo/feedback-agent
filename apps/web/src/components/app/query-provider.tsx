"use client";

import {
  Suspense,
  lazy,
  useEffect,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { getQueryClient } from "@/lib/query/client";

/**
 * TanStack Query's devtools: every query and its response, and every mutation. Always on in development. In
 * any other environment they are off, and cost nothing (a separate chunk that is never fetched), until you
 * ask for them: `localStorage.showbugDevtools = "1"` and reload, or open any dashboard page once with
 * `?devtools=1` (`?devtools=0` turns them off again).
 */
const KEY = "showbugDevtools";
const Devtools = lazy(() =>
  (process.env.NODE_ENV === "development"
    ? import("@tanstack/react-query-devtools")
    : import("@tanstack/react-query-devtools/production")
  ).then((m) => ({ default: m.ReactQueryDevtools })),
);

const wanted = () => {
  try {
    return (
      process.env.NODE_ENV === "development" ||
      localStorage.getItem(KEY) === "1" ||
      new URLSearchParams(location.search).get("devtools") === "1"
    );
  } catch {
    return false;
  }
};
const never = () => () => {};

function DevtoolsGate() {
  const on = useSyncExternalStore(never, wanted, () => false);
  useEffect(() => {
    try {
      const flag = new URLSearchParams(location.search).get("devtools");
      if (flag === "1") localStorage.setItem(KEY, "1");
      if (flag === "0") localStorage.removeItem(KEY);
    } catch {
      // Storage can be blocked; the flag then lasts for this page only.
    }
  }, []);
  if (!on) return null;
  return (
    <Suspense fallback={null}>
      <Devtools initialIsOpen={false} buttonPosition="bottom-right" />
    </Suspense>
  );
}

/** The dashboard's QueryClient: one per server render, one for the life of the page in the browser. */
export function QueryProvider({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={getQueryClient()}>
      {children}
      <DevtoolsGate />
    </QueryClientProvider>
  );
}
