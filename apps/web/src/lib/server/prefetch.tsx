import "server-only";

import { cache } from "react";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { HydrationBoundary, dehydrate, hashKey } from "@tanstack/react-query";
import { makeQueryClient } from "@/lib/query/client";
import { ROLES, atLeast, type Me, type Role } from "@/lib/platform";
import { Q, pageUrl, type Paged, type Query } from "@/lib/query/queries";
import { PlatformError, call, readToken } from "./session";

/** One QueryClient per request, so a layout and a page that want the same answer ask the API once. */
const requestClient = cache(makeQueryClient);

/**
 * Starts the API calls a subtree reads, all at once, and hands them to the browser as they are: the page
 * does not wait for them. What is already answered is in the first HTML; the rest streams in as it
 * arrives, and the client components read it from the shared cache (`useApi`). The browser keeps it, so
 * the next visit to the same page opens at once.
 */
export async function Hydrate({
  queries,
  children,
}: {
  queries: Query<unknown>[];
  children: React.ReactNode;
}) {
  // Per request, never prerendered: the query cache stamps the time on what it holds.
  await connection();
  const token = await readToken();
  if (!token) redirect("/login");
  const client = requestClient();
  const mine = new Set<string>();
  // What the API refuses this person is left to the browser, which only asks if the page shows it: a prefetch
  // that is refused fails after the page was sent, and streams to the browser as a logged server error.
  const allowed = queries.some((q) => q.minRole)
    ? await roleFor(token)
    : undefined;
  for (const q of queries) {
    if (q.minRole && !(allowed && atLeast(allowed(q.key), q.minRole))) continue;
    mine.add(hashKey(q.key));
    // A paged read is prefetched as one, so the browser finds the same shape under the key: its first page.
    void (q.paged
      ? client.prefetchInfiniteQuery({
          queryKey: q.key,
          staleTime: q.staleTime,
          initialPageParam: "",
          queryFn: ({ pageParam }) =>
            call<Paged>(pageUrl(q.path, pageParam), { token }),
          getNextPageParam: (last: Paged) => last.nextCursor ?? undefined,
        })
      : client.prefetchQuery({
          queryKey: q.key,
          staleTime: q.staleTime,
          queryFn: () => call(q.path, { token }),
        }));
  }
  return (
    <HydrationBoundary
      state={dehydrate(client, {
        // A call that has already failed is not sent: the browser asks again and gets the real error.
        shouldDehydrateQuery: (query) =>
          mine.has(query.queryHash) && query.state.status !== "error",
      })}
    >
      {children}
    </HydrationBoundary>
  );
}

/**
 * The signed-in person's role in the organisation of each query (its key is `["org", id, ...]`), from the `me`
 * the shell already asked for (one call per request). Undefined if it cannot be read: nothing role-gated is
 * prefetched then.
 */
async function roleFor(
  token: string,
): Promise<((key: readonly unknown[]) => Role) | undefined> {
  try {
    const me = await requestClient().fetchQuery({
      queryKey: Q.me().key,
      staleTime: Q.me().staleTime,
      queryFn: () => call<Me>(Q.me().path, { token }),
    });
    return (key) => me.orgs.find((org) => org.id === key[1])?.role ?? ROLES[0];
  } catch {
    return undefined;
  }
}

/**
 * One read, waited for, from the same per-request cache `Hydrate` fills (so it is asked once). For a page that
 * must know an answer before it draws: which projects a filter may name, whether a session is there.
 */
export async function read<T>(q: Query<T>): Promise<T> {
  await connection();
  const token = await readToken();
  if (!token) redirect("/login");
  return requestClient().fetchQuery({
    queryKey: q.key,
    staleTime: q.staleTime,
    queryFn: () => call<T>(q.path, { token }),
  });
}

/**
 * Whether what `q` reads is there: false only for a 404, which the page then shows itself. Left to the client,
 * the page would fail as it renders on the server and the browser would ask again for what is not there, an
 * error in the console both times. Any other failure is the page's to show, as before.
 */
export async function found(q: Query<unknown>): Promise<boolean> {
  try {
    await read(q);
    return true;
  } catch (error) {
    if (error instanceof PlatformError) return error.status !== 404;
    throw error; // a redirect to the sign-in page, for one
  }
}
