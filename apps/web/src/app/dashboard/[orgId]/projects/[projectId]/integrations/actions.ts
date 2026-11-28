"use server";

import { refresh } from "next/cache";
import { messageFor } from "@/lib/platform";
import { PlatformError, authed, seg } from "@/lib/server/session";
import type {
  Delivery,
  Destination,
  Options,
} from "@/components/integrations/types";

export type Result<T = null> =
  { ok: true; data: T } | { ok: false; error: string };

const MESSAGES: Record<string, string> = {
  linear_oauth_not_configured:
    "Linear sign-in is not set up on this server. Paste an API key instead.",
  github_app_not_configured:
    "The GitHub App is not set up on this server. Use a fine-grained token instead.",
  provider_refused: "The provider refused those credentials.",
  provider_unavailable: "The provider did not answer. Try again in a minute.",
  too_many_destinations:
    "This project already has the most integrations it can hold.",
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

async function attempt<T>(work: () => Promise<T>): Promise<Result<T>> {
  try {
    const data = await work();
    refresh();
    return { ok: true, data };
  } catch (error) {
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error: MESSAGES[error.code] ?? messageFor(error.code),
      };
    }
    throw error;
  }
}

const base = (orgId: string, projectId: string) =>
  `/orgs/${seg(orgId)}/projects/${seg(projectId)}/integrations`;

export async function startConnect(
  orgId: string,
  projectId: string,
  provider: "linear" | "github",
) {
  return attempt(() =>
    authed<{ url: string }>(`${base(orgId, projectId)}/${provider}/oauth`, {
      method: "POST",
    }),
  );
}

export async function connectLinearKey(
  orgId: string,
  projectId: string,
  apiKey: string,
) {
  return attempt(() =>
    authed<Destination>(`${base(orgId, projectId)}/linear/api-key`, {
      method: "POST",
      body: { apiKey: apiKey.trim() },
    }),
  );
}

export async function connectGitHubToken(
  orgId: string,
  projectId: string,
  token: string,
) {
  return attempt(() =>
    authed<Destination>(`${base(orgId, projectId)}/github/pat`, {
      method: "POST",
      body: { token: token.trim() },
    }),
  );
}

export async function createWebhook(
  orgId: string,
  projectId: string,
  url: string,
  events: string[],
) {
  return attempt(() =>
    authed<{ destination: Destination; secret: string }>(
      `${base(orgId, projectId)}/webhook`,
      { method: "POST", body: { url: url.trim(), events } },
    ),
  );
}

export async function updateDestination(
  orgId: string,
  projectId: string,
  destinationId: string,
  patch: Record<string, unknown>,
) {
  return attempt(() =>
    authed<Destination>(`${base(orgId, projectId)}/${seg(destinationId)}`, {
      method: "PATCH",
      body: patch,
    }),
  );
}

export async function loadOptions(
  orgId: string,
  projectId: string,
  destinationId: string,
  query: { team?: string; repo?: string } = {},
): Promise<Result<Options>> {
  const params = new URLSearchParams(
    Object.entries(query).filter(([, v]) => v) as [string, string][],
  );
  try {
    const data = await authed<Options>(
      `${base(orgId, projectId)}/${seg(destinationId)}/options?${params}`,
    );
    return { ok: true, data };
  } catch (error) {
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error: MESSAGES[error.code] ?? messageFor(error.code),
      };
    }
    throw error;
  }
}

export async function testDestination(
  orgId: string,
  projectId: string,
  destinationId: string,
) {
  return attempt(() =>
    authed<{
      ok: boolean;
      code: number | null;
      latencyMs: number;
      error: string | null;
    }>(`${base(orgId, projectId)}/${seg(destinationId)}/test`, {
      method: "POST",
    }),
  );
}

export async function rotateSecret(
  orgId: string,
  projectId: string,
  destinationId: string,
) {
  return attempt(() =>
    authed<{ destination: Destination; secret: string }>(
      `${base(orgId, projectId)}/${seg(destinationId)}/rotate-secret`,
      { method: "POST" },
    ),
  );
}

export async function removeDestination(
  orgId: string,
  projectId: string,
  destinationId: string,
) {
  return attempt(async () => {
    await authed(`${base(orgId, projectId)}/${seg(destinationId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

export async function retryDelivery(
  orgId: string,
  projectId: string,
  deliveryId: string,
) {
  return attempt(() =>
    authed<Delivery>(
      `${base(orgId, projectId)}/deliveries/${seg(deliveryId)}/retry`,
      { method: "POST" },
    ),
  );
}
