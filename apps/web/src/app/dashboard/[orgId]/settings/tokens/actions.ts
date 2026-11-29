"use server";

import { errorMessage } from "@/lib/platform";
import { PlatformError, authed, seg } from "@/lib/server/session";

export type Result<T = null> =
  { ok: true; data: T } | { ok: false; error: string; code?: string };

export type TokenScope = { name: string; description: string };

export type ApiToken = {
  id: string;
  name: string;
  scopes: string[];
  /** The last four characters of the secret. */
  hint: string;
  status: "active" | "expired" | "revoked";
  createdAt: string;
  expiresAt: string;
  lastUsedAt: string | null;
  revokedAt: string | null;
  createdBy: string;
};

/** The only response that carries the secret. */
export type CreatedApiToken = ApiToken & { token: string };

const ADMINS_ONLY = "Only owners and admins can manage API tokens.";

const MESSAGES: Record<string, string> = {
  invalid_name: "Give the token a name of 1 to 80 characters.",
  invalid_scopes: "Choose at least one permission.",
  invalid_expiry: "Choose an expiry between 1 and 365 days.",
  token_limit:
    "This organisation has reached its limit of active tokens. Revoke one first.",
  forbidden: ADMINS_ONLY,
  session_required: ADMINS_ONLY,
};

async function attempt<T>(work: () => Promise<T>): Promise<Result<T>> {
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

const base = (orgId: string) => `/orgs/${seg(orgId)}/tokens`;

/** Creates a token as the signed-in user. The API checks the role; `data.token` is the secret, shown once. */
export async function createToken(
  orgId: string,
  name: string,
  scopes: string[],
  expiresInDays: number,
) {
  return attempt(() =>
    authed<CreatedApiToken>(base(orgId), {
      method: "POST",
      body: {
        name: typeof name === "string" ? name.trim() : "",
        scopes,
        expiresInDays,
      },
    }),
  );
}

export async function revokeToken(orgId: string, tokenId: string) {
  return attempt(async () => {
    await authed(`${base(orgId)}/${seg(tokenId)}`, { method: "DELETE" });
    return null;
  });
}
