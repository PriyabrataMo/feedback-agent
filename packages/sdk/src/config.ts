import type { ApiClient } from "./api";
import { ApiError, isApiError } from "./errors";
import { CONFIG_RETRY_DELAYS_MS, withRetry, type Sleep } from "./retry";

export type ConfigResult =
  /** 200 with `enabled: true`: the only case that renders the button. */
  | { kind: "ready" }
  /** 200 with `enabled: false`: the project switched the widget off. */
  | { kind: "disabled" }
  | { kind: "failed"; error: unknown };

/**
 * GET /config. A bad public key or a non-allow-listed origin is answered without CORS headers, so the browser
 * reports it as a network error; that looks transient, hence the (short) retries.
 */
export async function loadConfig(
  api: ApiClient,
  sleep?: Sleep,
): Promise<ConfigResult> {
  try {
    const body = await withRetry(() => api.get<unknown>("/config"), {
      delaysMs: CONFIG_RETRY_DELAYS_MS,
      sleep,
    });
    const enabled = (body as { enabled?: unknown } | null)?.enabled;
    if (typeof enabled !== "boolean")
      return { kind: "failed", error: new ApiError(200, "bad_response") };
    return enabled ? { kind: "ready" } : { kind: "disabled" };
  } catch (error) {
    return { kind: "failed", error };
  }
}

/** The one console.warn an integrator sees when the widget cannot start. */
export function configWarning(error: unknown): string {
  const detail = !isApiError(error)
    ? "unexpected error"
    : error.status === 0
      ? `no response: ${error.code}`
      : `HTTP ${error.status} ${error.code}`;
  return `[showbug] The report button is hidden because the widget configuration could not be loaded (${detail}). Check that data-key is a valid public key for this project and that this site's origin is in the project's allowed origins.`;
}
