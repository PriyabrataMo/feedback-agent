"use server";

import type { Connection, Options } from "@/components/integrations/types";
import { attempt, type Result } from "@/lib/server/integrations";
import { authed, seg } from "@/lib/server/session";

export type { Result };

const base = (orgId: string) => `/orgs/${seg(orgId)}/connections`;

/** Linear or GitHub in a browser: the answer is where to send the person. `projectId` is where to come back to. */
export async function startConnect(
  orgId: string,
  provider: "linear" | "github",
  projectId?: string,
) {
  return attempt(() =>
    authed<{ url: string }>(`${base(orgId)}/${provider}/oauth`, {
      method: "POST",
      body: projectId ? { projectId } : {},
    }),
  );
}

export async function connectLinearKey(orgId: string, apiKey: string) {
  return attempt(() =>
    authed<Connection>(`${base(orgId)}/linear/api-key`, {
      method: "POST",
      body: { apiKey: apiKey.trim() },
    }),
  );
}

export async function connectGitHubToken(orgId: string, token: string) {
  return attempt(() =>
    authed<Connection>(`${base(orgId)}/github/pat`, {
      method: "POST",
      body: { token: token.trim() },
    }),
  );
}

export async function testConnection(orgId: string, connectionId: string) {
  return attempt(() =>
    authed<{
      ok: boolean;
      code: number | null;
      latencyMs: number;
      error: string | null;
    }>(`${base(orgId)}/${seg(connectionId)}/test`, { method: "POST" }),
  );
}

export async function disconnectConnection(
  orgId: string,
  connectionId: string,
) {
  return attempt(async () => {
    await authed(`${base(orgId)}/${seg(connectionId)}`, { method: "DELETE" });
    return null;
  });
}

/** Linear teams, labels and projects, or GitHub repositories and labels, read live from the provider. */
export async function loadOptions(
  orgId: string,
  connectionId: string,
  query: { team?: string; repo?: string } = {},
): Promise<Result<Options>> {
  const params = new URLSearchParams(
    Object.entries(query).filter(([, v]) => v) as [string, string][],
  );
  return attempt(() =>
    authed<Options>(`${base(orgId)}/${seg(connectionId)}/options?${params}`),
  );
}
