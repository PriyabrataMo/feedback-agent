import { unstable_isUnrecognizedActionError } from "next/navigation";
import { toast } from "sonner";

const KEY = "sb_reloaded_for_update";
/** At most one reload a minute: a server that keeps refusing must not put the page in a loop. */
const ONCE_PER = 60_000;

type Env = {
  storage: Pick<Storage, "getItem" | "setItem">;
  now: () => number;
  notify: (message: string) => void;
  reload: () => void;
};

const browser = (): Env => ({
  storage: window.sessionStorage,
  now: Date.now,
  notify: (message) => toast(message),
  reload: () => setTimeout(() => window.location.reload(), 800),
});

/**
 * A server action the server does not know means Showbug was deployed since this page loaded (HTTP 409,
 * UnrecognizedActionError). Says so and reloads once. True when it reloads.
 */
export function reloadForNewBuild(error: unknown, env?: Env): boolean {
  if (!unstable_isUnrecognizedActionError(error)) return false;
  const { storage, now, notify, reload } = env ?? browser();
  try {
    if (now() - Number(storage.getItem(KEY) ?? 0) < ONCE_PER) return false;
    storage.setItem(KEY, String(now()));
  } catch {
    return false; // no session storage: no guard, so no reload
  }
  notify("Showbug was just updated. Reloading…");
  reload();
  return true;
}

/** Calls a server action; on a page older than the deploy it reloads instead of failing without a word. */
export function fresh<A extends unknown[], R>(
  action: (...args: A) => Promise<R>,
): (...args: A) => Promise<R> {
  return async (...args) => {
    try {
      return await action(...args);
    } catch (error) {
      // The page is about to reload: leave the caller waiting rather than showing an error for a moment.
      if (reloadForNewBuild(error)) return new Promise<R>(() => {});
      throw error;
    }
  };
}
