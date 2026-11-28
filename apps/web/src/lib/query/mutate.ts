import {
  MutationObserver,
  type QueryClient,
  type QueryKey,
} from "@tanstack/react-query";
import { fresh } from "@/lib/stale-build";
import { getQueryClient } from "./client";

/** What a server action answers (app/actions.ts). */
export type Outcome<T> =
  { ok: true; data: T } | { ok: false; error: string; code?: string };

type Change<T> = {
  /** Shown under "Mutations" in the devtools. */
  name: string;
  work: () => Promise<Outcome<T>>;
  /** The reads this changes, by key prefix: refetched once the change is settled, so the screen shows the truth. */
  invalidate?: readonly QueryKey[];
  /** Edits the cache before the server answers and returns the undo. Only where a refusal is the exception. */
  optimistic?: (client: QueryClient) => () => void;
  /** Do not wait for the refetch: the caller already put the result in the cache. */
  quiet?: boolean;
};

/**
 * Runs a server action as a TanStack mutation. A change that cannot be guessed (a new key, a new invite) shows
 * its result when the refetch lands; one that can be (a role, a revoke) shows at once and is put back if refused.
 */
export function change<T>({
  name,
  work,
  invalidate = [],
  optimistic,
  quiet,
}: Change<T>): Promise<Outcome<T>> {
  const client = getQueryClient();
  const refetch = () =>
    Promise.all(
      invalidate.map((queryKey) => client.invalidateQueries({ queryKey })),
    );
  return new MutationObserver<
    Outcome<T>,
    Error,
    void,
    (() => void) | undefined
  >(client, {
    mutationKey: [name],
    mutationFn: fresh(work),
    onMutate: async () => {
      await Promise.all(
        invalidate.map((queryKey) => client.cancelQueries({ queryKey })),
      );
      return optimistic?.(client);
    },
    onSuccess: (result, _vars, undo) => {
      if (!result.ok) undo?.();
    },
    onError: (_error, _vars, undo) => undo?.(),
    onSettled: () => (optimistic || quiet ? void refetch() : refetch()),
  }).mutate(undefined);
}

/** Edits one cached answer and returns the undo that puts the old one back. */
export function patch<T>(
  client: QueryClient,
  key: QueryKey,
  edit: (data: T) => T,
): () => void {
  const before = client.getQueryData<T>(key);
  if (before !== undefined) client.setQueryData<T>(key, edit(before));
  return () => {
    if (before !== undefined) client.setQueryData<T>(key, before);
  };
}
