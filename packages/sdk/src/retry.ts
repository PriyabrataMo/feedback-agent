import { isRetryable } from "./errors";

export type Sleep = (ms: number) => Promise<void>;
export const sleep: Sleep = (ms) =>
  new Promise((resolve) => setTimeout(resolve, ms));

// Waits before each retry, in ms. A call runs once, then once more after each delay.
/** /config at load: two retries (a bad key or origin looks like a network error to fetch, so it is retried too). */
export const CONFIG_RETRY_DELAYS_MS = [1000, 3000] as const;
/** /end is idempotent on the server, so repeating it is always safe. */
export const END_RETRY_DELAYS_MS = [500, 1500, 4000] as const;
/** /cancel is idempotent too; the panel does not wait for it, so keep it short. */
export const CANCEL_RETRY_DELAYS_MS = [500, 1500] as const;
export const UPLOAD_RETRY_DELAYS_MS = [500, 1000] as const;

export type RetryOptions = {
  delaysMs: readonly number[];
  /** Defaults to network errors, 5xx and 429. */
  shouldRetry?: (error: unknown) => boolean;
  sleep?: Sleep;
};

/** Waits for `promise` to settle, either way, for at most `ms`. Never rejects. */
export function settleWithin(
  promise: Promise<unknown>,
  ms: number,
): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    const done = () => {
      clearTimeout(timer);
      resolve();
    };
    promise.then(done, done);
  });
}

/** Runs `fn` until it succeeds, a non-retryable error is thrown, or the delays run out (then the last error is thrown). */
export async function withRetry<T>(
  fn: (attempt: number) => Promise<T>,
  { delaysMs, shouldRetry = isRetryable, sleep: wait = sleep }: RetryOptions,
): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await fn(attempt);
    } catch (err) {
      if (attempt >= delaysMs.length || !shouldRetry(err)) throw err;
      await wait(delaysMs[attempt]);
    }
  }
}
