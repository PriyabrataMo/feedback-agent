import "server-only";

import { errorMessage } from "@/lib/platform";
import { PlatformError } from "@/lib/server/session";

/** What a server action answers: the data, or why not (with the API's code, for the form to place). */
export type Result<T = null> =
  { ok: true; data: T } | { ok: false; error: string; code?: string };

/** The sentences for the codes integrations can answer with; anything else gets the shared wording. */
export const MESSAGES: Record<string, string> = {
  linear_oauth_not_configured:
    "Linear sign-in is not set up on this server. Paste an API key instead.",
  github_app_not_configured:
    "The GitHub App is not set up on this server. Use a fine-grained token instead.",
  provider_refused: "The provider refused those credentials.",
  provider_unavailable: "The provider did not answer. Try again in a minute.",
  too_many_destinations:
    "This project already has the most integrations it can hold.",
  too_many_connections:
    "This organisation already has the most connections it can hold.",
  connection_unavailable:
    "That connection needs to be reconnected before it can be used.",
  connection_mismatch: "That connection is for a different provider.",
  webhook_https_required: "The webhook URL must use https.",
  webhook_private_address:
    "That URL points at a private or local address, which is not allowed.",
  webhook_unresolvable: "That host name does not resolve.",
  webhook_bad_url: "That is not a valid URL.",
  invalid_repo: "Pick a repository as owner/name.",
  setup_incomplete: "Finish the setup before turning this on.",
  invalid_events: "Pick at least one event.",
  invalid_api_key: "Paste the API key.",
  invalid_token: "Paste the token.",
};

export async function attempt<T>(work: () => Promise<T>): Promise<Result<T>> {
  try {
    return { ok: true, data: await work() };
  } catch (error) {
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error:
          MESSAGES[error.code] ?? errorMessage(error.code, error.retryAfter),
        code: error.code,
      };
    }
    throw error;
  }
}
