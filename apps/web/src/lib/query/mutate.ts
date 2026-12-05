import {
  MutationObserver,
  type QueryClient,
  type QueryKey,
  hashKey,
  partialMatchKey,
} from "@tanstack/react-query";
import { unstable_rethrow } from "next/navigation";
import { messageFor } from "@/lib/platform";
import { fresh } from "@/lib/stale-build";
import { getQueryClient } from "./client";

/** What a server action answers (app/actions.ts). */
export type Outcome<T> =
  { ok: true; data: T } | { ok: false; error: string; code?: string };

type Change<T> = {
  /** Shown under "Mutations" in the devtools. */
  name: string;
  work: () => Promise<Outcome<T>>;
  /**
   * The reads this changes, by key prefix: refetched once the change is settled, so the screen shows the truth.
   * One that a guessed change still on its way also changes is refetched once that one is settled instead.
   */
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
export function change<T>(spec: Change<T>): Promise<Outcome<T>> {
  return changeWith(getQueryClient(), spec);
}

/** A change the server has not answered yet: what it refetches when it is settled, and when that is done. */
type OnItsWay = {
  guessed: boolean;
  keys: QueryKey[];
  refetched: Promise<unknown>;
};

const onTheirWay = new WeakMap<QueryClient, Set<OnItsWay>>();
const overlap = (a: QueryKey, b: QueryKey) =>
  partialMatchKey(a, b) || partialMatchKey(b, a);

/** `change` on a given cache (tests use their own). */
export function changeWith<T>(
  client: QueryClient,
  { name, work, invalidate = [], optimistic, quiet }: Change<T>,
): Promise<Outcome<T>> {
  const running = onTheirWay.get(client) ?? new Set<OnItsWay>();
  onTheirWay.set(client, running);
  let refetched = () => {};
  const self: OnItsWay = {
    guessed: !!optimistic,
    keys: [...invalidate],
    refetched: new Promise<void>((resolve) => (refetched = resolve)),
  };
  running.add(self);
  // Server actions run one at a time: a refetch started now can be answered before a guessed change made since
  // reaches the server, and would show the old value over that guess until it is settled too. Such a read is
  // left to the last of those changes; the rest are refetched now.
  const refetch = () => {
    running.delete(self);
    const now: QueryKey[] = [];
    const after = new Set<OnItsWay>();
    for (const key of self.keys) {
      const later = [...running]
        .reverse()
        .find(
          (other) => other.guessed && other.keys.some((k) => overlap(k, key)),
        );
      if (!later) now.push(key);
      else {
        if (!later.keys.some((k) => hashKey(k) === hashKey(key)))
          later.keys.push(key);
        after.add(later);
      }
    }
    const done = Promise.all([
      ...now.map((queryKey) => client.invalidateQueries({ queryKey })),
      ...[...after].map((later) => later.refetched),
    ]);
    void done.then(refetched, refetched);
    return done;
  };
  return new MutationObserver<
    Outcome<T>,
    Error,
    void,
    (() => void) | undefined
  >(client, {
    mutationKey: [name],
    // A server action that never answers (offline, a timed-out function) throws. Callers expect an answer, and
    // a throw left their buttons disabled or took the page to its error screen: it becomes a refusal.
    mutationFn: async () => {
      try {
        return await fresh(work)();
      } catch (error) {
        unstable_rethrow(error); // a redirect: Next is navigating
        return {
          ok: false,
          code: "api_unreachable",
          error: messageFor("api_unreachable"),
        };
      }
    },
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
