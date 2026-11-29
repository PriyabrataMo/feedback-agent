"use server";

import { attempt, type Result } from "@/lib/server/integrations";
import { authed, seg } from "@/lib/server/session";
import type { Delivery, Destination } from "@/components/integrations/types";

export type { Result };

const base = (orgId: string, projectId: string) =>
  `/orgs/${seg(orgId)}/projects/${seg(projectId)}/integrations`;

/** A Linear or GitHub destination: one of the organisation's connections and where in it reports go. */
export async function createDestination(
  orgId: string,
  projectId: string,
  body: Record<string, unknown>,
) {
  return attempt(() =>
    authed<Destination>(base(orgId, projectId), { method: "POST", body }),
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

/** A Slack channel's incoming webhook. The URL is sealed and never shown again. */
export async function createSlack(
  orgId: string,
  projectId: string,
  url: string,
  minSeverity: "any" | "high",
) {
  return attempt(() =>
    authed<{ destination: Destination }>(`${base(orgId, projectId)}/slack`, {
      method: "POST",
      body: { url: url.trim(), minSeverity },
    }),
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

export async function sendTestIssue(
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
      externalId: string | null;
      url: string | null;
      closed: boolean;
      closeError: string | null;
    }>(`${base(orgId, projectId)}/${seg(destinationId)}/test-issue`, {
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
