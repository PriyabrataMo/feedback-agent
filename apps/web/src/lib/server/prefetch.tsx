import "server-only";

import { cache } from "react";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { HydrationBoundary, dehydrate, hashKey } from "@tanstack/react-query";
import { makeQueryClient } from "@/lib/query/client";
import { pageUrl, type Paged, type Query } from "@/lib/query/queries";
import { call, readToken } from "./session";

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
  for (const q of queries) {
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
