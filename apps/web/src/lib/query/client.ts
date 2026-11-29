import {
  QueryCache,
  QueryClient,
  defaultShouldDehydrateQuery,
  isServer,
} from "@tanstack/react-query";
import { ApiError } from "./fetcher";

/**
 * One QueryClient per server request (see lib/server/prefetch.tsx) and a single one in the browser, so
 * what a page loaded is still there when the next page asks for it. Keys all start with the org id
 * (queries.ts), so another organisation's data is never read from the cache.
 */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({
      // The API ended the session: leave (a full load, so nothing of this user stays in memory), instead of
      // showing an error on every panel.
      onError: (error) => {
        if (
          !isServer &&
          !leaving &&
          error instanceof ApiError &&
          error.status === 401
        ) {
          window.location.replace("/login?error=unauthenticated");
        }
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 10 * 60_000,
        refetchOnWindowFocus: true,
        // A 4xx is an answer, not a hiccup. A failed server prefetch is retried here, from the browser.
        retry: (count, error) =>
          !isServer &&
          count < 2 &&
          !(error instanceof ApiError && error.status < 500),
        retryDelay: (attempt) => Math.min(300 * 2 ** attempt, 2000),
      },
      dehydrate: {
        // Queries still loading are sent too: their results stream into the page when the server has them.
        shouldDehydrateQuery: (query) =>
          defaultShouldDehydrateQuery(query) ||
          query.state.status === "pending",
      },
    },
  });
}

let browserClient: QueryClient | undefined;
// Signing out: the panels still on screen refetch once the cache is cleared, and one that lands after the session
// is gone gets a 401. That is the sign-out itself, not an expired session, so it must not win the redirect.
let leaving = false;

export function getQueryClient(): QueryClient {
  if (isServer) return makeQueryClient();
  return (browserClient ??= makeQueryClient());
}

/** Forget everything: on sign-out, sign-in and when the list of organisations changes, so nothing stale is shown. */
export function clearQueries(): void {
  leaving = false;
  browserClient?.clear();
}

/** Forget everything on sign-out, and let the sign-out's own redirect go to the sign-in page. */
export function signingOut(): void {
  clearQueries();
  leaving = true;
}

/** Forget every other organisation's data: when the user switches organisation. */
export function keepOnlyOrg(orgId: string): void {
  browserClient?.removeQueries({
    predicate: ({ queryKey: [scope, id] }) => scope === "org" && id !== orgId,
  });
}
