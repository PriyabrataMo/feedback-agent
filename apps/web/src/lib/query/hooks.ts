"use client";

import { notFound } from "next/navigation";
import {
  useQuery,
  useQueryClient,
  useSuspenseInfiniteQuery,
  useSuspenseQuery,
  type QueryClient,
  type UseSuspenseQueryOptions,
} from "@tanstack/react-query";
import { fetchApi } from "./fetcher";
import { Q, pageUrl, queriesForHref, type Paged, type Query } from "./queries";

const options = <T>(q: Query<T>) => ({
  queryKey: q.key,
  queryFn: ({ signal }: { signal: AbortSignal }) => fetchApi<T>(q.path, signal),
  staleTime: q.staleTime,
});

/** The same read a page at a time: the page param is the cursor, empty for the first page. */
const pageOptions = <T extends Paged>(q: Query<T>) => ({
  queryKey: q.key,
  queryFn: ({
    pageParam,
    signal,
  }: {
    pageParam: string;
    signal: AbortSignal;
  }) => fetchApi<T>(pageUrl(q.path, pageParam), signal),
  initialPageParam: "",
  getNextPageParam: (last: T) => last.nextCursor ?? undefined,
  staleTime: q.staleTime,
});

/**
 * Reads a dashboard query, suspending until it has data: from the server's streamed answer or the cache the
 * browser already holds. A refetch later keeps showing the data it has. A failure goes to the error boundary.
 */
export function useApi<T>(
  q: Query<T>,
  extra?: Pick<UseSuspenseQueryOptions<T>, "refetchInterval">,
): T {
  return useSuspenseQuery({ ...options(q), ...extra }).data;
}

/**
 * Reads a paged query: the pages loaded so far and `fetchNextPage` for the next one. Like `useApi` it suspends
 * until the first page is there, from the server's streamed answer or the cache.
 */
export function useApiPages<T extends Paged>(q: Query<T>) {
  return useSuspenseInfiniteQuery(pageOptions(q));
}

/** The signed-in user, and the organisation in the URL as they see it. An organisation they are not in is a 404. */
export function useOrg(orgId: string) {
  const me = useApi(Q.me());
  const org = me.orgs.find((candidate) => candidate.id === orgId);
  if (!org) notFound();
  return { me, org };
}

export const useProjects = (orgId: string) =>
  useApi(Q.projects(orgId)).projects;

/** Warms the data behind a dashboard link; it costs nothing when the cache is fresh. */
export function prefetchHref(client: QueryClient, href: string): void {
  for (const q of queriesForHref(href)) {
    void (q.paged
      ? client.prefetchInfiniteQuery(pageOptions(q as Query<Paged>))
      : client.prefetchQuery(options(q)));
  }
}

export const usePrefetchHref = () => {
  const client = useQueryClient();
  return (href: string) => prefetchHref(client, href);
};

/** The same read without suspending: undefined until it lands, and stays undefined if it fails (an optional extra). */
export function useApiIfAny<T>(q: Query<T>): T | undefined {
  return useQuery(options(q)).data;
}
