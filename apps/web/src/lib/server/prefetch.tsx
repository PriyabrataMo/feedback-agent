import "server-only";

import { cache } from "react";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { HydrationBoundary, dehydrate, hashKey } from "@tanstack/react-query";
import { makeQueryClient } from "@/lib/query/client";
import type { Me } from "@/lib/platform";
import {
  Q,
  pageUrl,
  prefetchable,
  type Paged,
  type Query,
} from "@/lib/query/queries";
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
  // A paged read is prefetched as one, so the browser finds the same shape under the key: its first page.
  const start = (q: Query<unknown>) =>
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
  // What is not role-gated starts at once. The rest waits for who this person is (`me`, already on its way), and
  // only what the API lets them read is sent with the page: what it refuses is left to the browser (prefetchable).
  for (const q of queries) if (!q.minRole) start(q);
  const me = queries.some((q) => q.key[0] === "org")
    ? await meOf(token)
    : undefined;
  const mine = new Set<string>();
  for (const q of queries) {
    if (!prefetchable(q, me)) continue;
    if (q.minRole) start(q);
    mine.add(hashKey(q.key));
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
 * The signed-in person and their organisations, with their role in each, from the `me` the shell already asked
 * for (one call per request). Undefined if it cannot be read.
 */
async function meOf(token: string): Promise<Me | undefined> {
  try {
    return await requestClient().fetchQuery({
      queryKey: Q.me().key,
      staleTime: Q.me().staleTime,
      queryFn: () => call<Me>(Q.me().path, { token }),
    });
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
