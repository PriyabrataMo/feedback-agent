import { messageFor } from "@/lib/platform";

/** A failed dashboard call, in the API's `{error: {code, message}}` shape. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * One read from the browser. It goes to this site's own `/api/bff/v1/...`, which adds the signed-in
 * user's token (the browser never holds it) and asks the API; the cookie travels with `credentials`.
 */
export async function fetchApi<T>(
  path: string,
  signal?: AbortSignal,
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/bff/v1${path}`, {
      credentials: "same-origin",
      headers: { accept: "application/json" },
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(503, "api_unreachable", messageFor("api_unreachable"));
  }
  if (res.ok) return (await res.json()) as T;
  const body = (await res.json().catch(() => null)) as {
    error?: { code?: string; message?: string };
  } | null;
  const code = body?.error?.code ?? "internal";
  throw new ApiError(
    res.status,
    code,
    body?.error?.message ?? messageFor(code),
  );
}
