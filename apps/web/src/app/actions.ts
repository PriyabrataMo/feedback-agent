"use server";

import { redirect } from "next/navigation";
import type {
  Comment,
  NotificationPreferences,
  NotificationSwitch,
} from "@/lib/insights";
import { deletedPath, type Retention } from "@/lib/retention";
import {
  errorMessage,
  messageFor,
  safeNext,
  type CreatedInvite,
  type CreatedProject,
  type Limits,
  type Org,
  type ProjectKey,
  type Role,
  type SavedView,
  type TriagePatch,
  type BulkUpdated,
  type User,
} from "@/lib/platform";
import type { SessionFilter } from "@/lib/sessions-filter";
import {
  PlatformError,
  authed,
  call,
  clearToken,
  readToken,
  seg,
  visitorAddress,
  writeToken,
} from "@/lib/server/session";

/**
 * Every dashboard mutation. Each one re-reads the session cookie and lets the API decide: the role
 * checks live there, so nothing here trusts what the page chose to render.
 */
export type Result<T = null> =
  { ok: true; data: T } | { ok: false; error: string; code?: string };

async function attempt<T>(work: () => Promise<T>): Promise<Result<T>> {
  try {
    return { ok: true, data: await work() };
  } catch (error) {
    // A redirect (an ended session) is not a PlatformError and passes straight through.
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error: errorMessage(error.code, error.retryAfter),
        code: error.code,
      };
    }
    throw error;
  }
}

const text = (value: unknown) =>
  typeof value === "string" ? value.trim() : "";

// ---- Session ----------------------------------------------------------------------------------

export async function signOut(): Promise<void> {
  const token = await readToken();
  if (token) {
    await call("/auth/logout", { method: "POST", token }).catch(() => null);
  }
  await clearToken();
  redirect("/login");
}

/** Local development only: the API refuses this route in production, and so does this action. */
export async function devSignIn(
  _prev: Result | null,
  form: FormData,
): Promise<Result> {
  if (process.env.NODE_ENV === "production") {
    return { ok: false, error: messageFor("not_found") };
  }
  let session: { token: string; user: User };
  try {
    session = await call("/auth/dev", {
      method: "POST",
      body: {
        email: text(form.get("email")),
        name: text(form.get("name")) || null,
      },
    });
  } catch (error) {
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error: errorMessage(error.code, error.retryAfter),
        code: error.code,
      };
    }
    throw error;
  }
  await writeToken(session.token);
  redirect(safeNext(form.get("next")));
}

/** The single demo account. The API answers 404 unless its DEMO_LOGIN_* settings are set. */
export async function demoSignIn(
  _prev: Result | null,
  form: FormData,
): Promise<Result> {
  let session: { token: string; user: User };
  try {
    session = await call("/auth/demo", {
      method: "POST",
      headers: await visitorAddress(),
      body: {
        email: text(form.get("email")),
        password: String(form.get("password") ?? ""),
      },
    });
  } catch (error) {
    if (error instanceof PlatformError) {
      return {
        ok: false,
        error: errorMessage(error.code, error.retryAfter),
        code: error.code,
      };
    }
    throw error;
  }
  await writeToken(session.token);
  redirect(safeNext(form.get("next")));
}

// ---- Organisations ----------------------------------------------------------------------------

export async function createOrg(
  _prev: Result | null,
  form: FormData,
): Promise<Result> {
  const result = await attempt(() =>
    authed<Org>("/orgs", {
      method: "POST",
      body: { name: text(form.get("name")) },
    }),
  );
  if (!result.ok) return result;
  redirect(`/dashboard/${result.data.id}`);
}

export async function renameOrg(orgId: string, name: string) {
  return attempt(() =>
    authed<Org>(`/orgs/${seg(orgId)}`, { method: "PATCH", body: { name } }),
  );
}

/** `null` goes back to the platform's default. Admins and owners; the API decides. */
export async function setRetention(orgId: string, days: number | null) {
  return attempt(() =>
    authed<Retention>(`/orgs/${seg(orgId)}/retention`, {
      method: "PUT",
      body: { days },
    }),
  );
}

/**
 * Owner only. The organisation is hidden at once and erased after a grace period, so on success this leaves for a
 * page of its own that says when: nothing under the organisation can be shown any more.
 */
export async function deleteOrg(
  orgId: string,
  confirm: string,
): Promise<Result> {
  const result = await attempt(() =>
    authed<{ status: string; purgeAfter: string }>(`/orgs/${seg(orgId)}`, {
      method: "DELETE",
      body: { confirm },
    }),
  );
  if (!result.ok) return result;
  redirect(deletedPath(orgId, result.data.purgeAfter));
}

// ---- Members and invites ----------------------------------------------------------------------

export async function changeRole(orgId: string, userId: string, role: Role) {
  return attempt(() =>
    authed<{ userId: string; role: Role }>(
      `/orgs/${seg(orgId)}/members/${seg(userId)}`,
      { method: "PATCH", body: { role } },
    ),
  );
}

export async function removeMember(orgId: string, userId: string) {
  return attempt(async () => {
    await authed(`/orgs/${seg(orgId)}/members/${seg(userId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

export async function leaveOrg(orgId: string, userId: string): Promise<Result> {
  const result = await removeMember(orgId, userId);
  if (!result.ok) return result;
  redirect("/dashboard");
}

export async function createInvite(orgId: string, email: string, role: Role) {
  return attempt(() =>
    authed<CreatedInvite>(`/orgs/${seg(orgId)}/invites`, {
      method: "POST",
      body: { email, role },
    }),
  );
}

/** A new link and a new email for a pending invite; the earlier link stops working. */
export async function resendInvite(orgId: string, inviteId: string) {
  return attempt(() =>
    authed<CreatedInvite>(
      `/orgs/${seg(orgId)}/invites/${seg(inviteId)}/resend`,
      { method: "POST", body: {} },
    ),
  );
}

/**
 * A new link for a pending invite, for an admin to send by hand. Showbug keeps only a hash of a link, so the
 * earlier one cannot be shown again: it stops working, the emailed one included.
 */
export async function renewInviteLink(orgId: string, inviteId: string) {
  return attempt(() =>
    authed<CreatedInvite>(`/orgs/${seg(orgId)}/invites/${seg(inviteId)}/link`, {
      method: "POST",
      body: {},
    }),
  );
}

export async function revokeInvite(orgId: string, inviteId: string) {
  return attempt(async () => {
    await authed(`/orgs/${seg(orgId)}/invites/${seg(inviteId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

export async function acceptInvite(token: string): Promise<Result> {
  const result = await attempt(() =>
    authed<{ orgId: string; role: Role }>(`/invites/${seg(token)}/accept`, {
      method: "POST",
      body: {},
    }),
  );
  if (!result.ok) return result;
  redirect(`/dashboard/${result.data.orgId}`);
}

// ---- Projects and keys ------------------------------------------------------------------------

export async function createProject(
  orgId: string,
  name: string,
  allowedOrigins: string[],
) {
  return attempt(() =>
    authed<CreatedProject>(`/orgs/${seg(orgId)}/projects`, {
      method: "POST",
      body: { name, allowedOrigins },
    }),
  );
}

export type ProjectPatch = {
  name?: string;
  allowedOrigins?: string[];
  reviewRequired?: boolean;
  status?: "active" | "suspended";
  limits?: Partial<Limits>;
};

export async function updateProject(
  orgId: string,
  projectId: string,
  patch: ProjectPatch,
) {
  return attempt(async () => {
    await authed(`/orgs/${seg(orgId)}/projects/${seg(projectId)}`, {
      method: "PATCH",
      body: patch,
    });
    return null;
  });
}

export async function createKey(
  orgId: string,
  projectId: string,
  label: string,
) {
  return attempt(() =>
    authed<ProjectKey>(`/orgs/${seg(orgId)}/projects/${seg(projectId)}/keys`, {
      method: "POST",
      body: { label: label || null },
    }),
  );
}

export async function revokeKey(
  orgId: string,
  projectId: string,
  keyId: string,
) {
  return attempt(async () => {
    await authed(
      `/orgs/${seg(orgId)}/projects/${seg(projectId)}/keys/${seg(keyId)}`,
      { method: "DELETE" },
    );
    return null;
  });
}

/** Sends the session again to what failed, and to each destination it has not reached; says how many were queued. */
export async function retryTicket(orgId: string, sessionId: string) {
  return attempt(() =>
    authed<{ ticketStatus: string | null; queued: number }>(
      `/orgs/${seg(orgId)}/sessions/${seg(sessionId)}/ticket/retry`,
      { method: "POST" },
    ),
  );
}

/** Admins and owners only (the API refuses anyone else). Removes the recording, replay, transcript and ticket log. */
export async function deleteSession(orgId: string, sessionId: string) {
  return attempt(async () => {
    await authed(`/orgs/${seg(orgId)}/sessions/${seg(sessionId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

// ---- Triage and saved views ---------------------------------------------------------------------

/** Where a session stands, who has it, how urgent it is. Members and up (the API refuses a viewer). */
export async function updateSession(
  orgId: string,
  sessionId: string,
  patch: TriagePatch,
) {
  return attempt(() =>
    authed<TriagePatch & { id: string }>(
      `/orgs/${seg(orgId)}/sessions/${seg(sessionId)}`,
      { method: "PATCH", body: patch },
    ),
  );
}

/** The same triage change for up to 100 sessions. */
export async function bulkUpdateSessions(
  orgId: string,
  ids: string[],
  patch: TriagePatch,
) {
  return attempt(() =>
    authed<BulkUpdated>(`/orgs/${seg(orgId)}/sessions/bulk`, {
      method: "POST",
      body: { ids, ...patch },
    }),
  );
}

export async function createView(
  orgId: string,
  name: string,
  filter: SessionFilter,
  shared: boolean,
) {
  return attempt(() =>
    authed<SavedView>(`/orgs/${seg(orgId)}/views`, {
      method: "POST",
      body: { name, filter, shared },
    }),
  );
}

export async function updateView(
  orgId: string,
  viewId: string,
  patch: { name?: string; shared?: boolean; filter?: SessionFilter },
) {
  return attempt(() =>
    authed<SavedView>(`/orgs/${seg(orgId)}/views/${seg(viewId)}`, {
      method: "PATCH",
      body: patch,
    }),
  );
}

export async function deleteView(orgId: string, viewId: string) {
  return attempt(async () => {
    await authed(`/orgs/${seg(orgId)}/views/${seg(viewId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

// ---- Comments on a session -------------------------------------------------------------------

const comments = (orgId: string, sessionId: string) =>
  `/orgs/${seg(orgId)}/sessions/${seg(sessionId)}/comments`;

/** `atMs` pins it to a moment of the recording; `mentions` are member ids picked from the members list. */
export async function createComment(
  orgId: string,
  sessionId: string,
  body: { body: string; atMs: number | null; mentions: string[] },
) {
  return attempt(() =>
    authed<Comment>(comments(orgId, sessionId), { method: "POST", body }),
  );
}

export async function updateComment(
  orgId: string,
  sessionId: string,
  commentId: string,
  body: { body?: string; mentions?: string[] },
) {
  return attempt(() =>
    authed<Comment>(`${comments(orgId, sessionId)}/${seg(commentId)}`, {
      method: "PATCH",
      body,
    }),
  );
}

export async function deleteComment(
  orgId: string,
  sessionId: string,
  commentId: string,
) {
  return attempt(async () => {
    await authed(`${comments(orgId, sessionId)}/${seg(commentId)}`, {
      method: "DELETE",
    });
    return null;
  });
}

// ---- Notifications ---------------------------------------------------------------------------

/** The signed-in member's own switches; only the ones sent change. */
export async function updateNotificationPrefs(
  orgId: string,
  preferences: Partial<Record<NotificationSwitch, boolean>>,
) {
  return attempt(() =>
    authed<NotificationPreferences>(
      `/orgs/${seg(orgId)}/notifications/preferences`,
      { method: "PUT", body: preferences },
    ),
  );
}
