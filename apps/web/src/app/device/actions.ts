"use server";

import type { Result } from "@/app/actions";
import { messageFor } from "@/lib/platform";
import { PlatformError, authed, seg } from "@/lib/server/session";

type Decision = { status: "approved" | "denied" };

/** One answer to a terminal's sign-in request. The API decides who may: nothing here trusts the page. */
async function decide(
  code: string,
  verb: "approve" | "deny",
  body: object,
): Promise<Result<Decision>> {
  try {
    const data = await authed<Decision>(
      `/device/requests/${seg(code)}/${verb}`,
      { method: "POST", body },
    );
    return { ok: true, data };
  } catch (error) {
    if (error instanceof PlatformError) {
      return { ok: false, error: messageFor(error.code), code: error.code };
    }
    throw error;
  }
}

/** Gives the terminal an API token for this organisation, with the scopes it asked for. */
export async function approveSignIn(code: string, orgId: string) {
  return decide(code, "approve", { orgId });
}

export async function denySignIn(code: string) {
  return decide(code, "deny", {});
}
