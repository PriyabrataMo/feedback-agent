import {
  bulkUpdateSessions,
  changeRole,
  createInvite,
  createView,
  deleteView,
  createKey,
  createComment,
  createProject,
  deleteComment,
  deleteSession,
  removeMember,
  renameOrg,
  renewInviteLink,
  resendInvite,
  retryTicket,
  revokeInvite,
  revokeKey,
  updateComment,
  updateNotificationPrefs,
  setRetention,
  updateProject,
  updateSession,
  updateView,
  type ProjectPatch,
} from "@/app/actions";
import {
  createDestination,
  createSlack,
  createWebhook,
  removeDestination,
  retryDelivery,
  rotateSecret,
  sendTestIssue,
  testDestination,
  updateDestination,
} from "@/app/dashboard/[orgId]/projects/[projectId]/integrations/actions";
import {
  connectGitHubToken,
  connectLinearKey,
  disconnectConnection,
  testConnection,
} from "@/app/dashboard/[orgId]/settings/integrations/actions";
import {
  createToken,
  revokeToken,
} from "@/app/dashboard/[orgId]/settings/tokens/actions";
import type { ApiToken } from "@/app/dashboard/[orgId]/settings/tokens/actions";
import type {
  Comment,
  NotificationPreferences,
  NotificationSwitch,
} from "@/lib/insights";
import type {
  Invite,
  Me,
  Member,
  Project,
  ProjectKey,
  Role,
  SavedView,
  Session,
  SessionDetail,
  TriagePatch,
} from "@/lib/platform";
import type { SessionFilter, SessionPage } from "@/lib/sessions-filter";
import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import { getQueryClient } from "./client";
import { change, patch } from "./mutate";
import { Q } from "./queries";

/**
 * Every change the dashboard makes: the server action, which reads does it make stale, and where the answer can
 * be shown before the server confirms. Components call these, never the actions, so a page is never left
 * showing what is no longer true. Any change to an organisation is also an entry in its audit log.
 */
const audit = (o: string) => Q.audit(o).key;
const integration = (o: string, p: string) => [
  Q.integrations(o, p).key,
  Q.deliveries(o, p).key,
];

/**
 * A triage change shown at once wherever the sessions are cached: their page and every list page. The refetch that
 * follows puts the list right (a session that no longer matches its filter leaves it then).
 */
function triaged(
  client: QueryClient,
  o: string,
  ids: readonly string[],
  fields: TriagePatch,
): () => void {
  const hit = new Set(ids);
  const edit = <S extends Session>(s: S): S =>
    hit.has(s.id) ? { ...s, ...fields } : s;
  const undo = ids.map((id) =>
    patch<SessionDetail>(client, Q.session(o, id).key, edit),
  );
  for (const [key] of client.getQueriesData<InfiniteData<SessionPage>>({
    queryKey: ["org", o, "sessions", "list"],
  })) {
    undo.push(
      patch<InfiniteData<SessionPage>>(client, key, (d) => ({
        ...d,
        pages: d.pages.map((p) => ({ ...p, sessions: p.sessions.map(edit) })),
      })),
    );
  }
  return () => undo.forEach((fn) => fn());
}

export const changes = {
  renameOrg: (o: string, name: string) =>
    change({
      name: "renameOrg",
      work: () => renameOrg(o, name),
      optimistic: (client) =>
        patch<Me>(client, Q.me().key, (me) => ({
          ...me,
          orgs: me.orgs.map((x) => (x.id === o ? { ...x, name } : x)),
        })),
      invalidate: [Q.me().key, audit(o)],
    }),

  /** `null` goes back to the default. The page shows the answer once the read refreshes: the API may refuse it. */
  setRetention: (o: string, days: number | null) =>
    change({
      name: "setRetention",
      work: () => setRetention(o, days),
      invalidate: [Q.retention(o).key, audit(o)],
    }),

  // ---- people ----
  changeRole: (o: string, userId: string, role: Role) =>
    change({
      name: "changeRole",
      work: () => changeRole(o, userId, role),
      optimistic: (client) =>
        patch<{ members: Member[] }>(client, Q.members(o).key, (d) => ({
          members: d.members.map((m) =>
            m.userId === userId ? { ...m, role } : m,
          ),
        })),
      invalidate: [Q.members(o).key, audit(o)],
    }),
  removeMember: (o: string, userId: string) =>
    change({
      name: "removeMember",
      work: () => removeMember(o, userId),
      optimistic: (client) =>
        patch<{ members: Member[] }>(client, Q.members(o).key, (d) => ({
          members: d.members.filter((m) => m.userId !== userId),
        })),
      invalidate: [Q.members(o).key, audit(o)],
    }),
  createInvite: (o: string, email: string, role: Role) =>
    change({
      name: "createInvite",
      work: () => createInvite(o, email, role),
      invalidate: [Q.invites(o).key, audit(o)],
    }),
  resendInvite: (o: string, inviteId: string) =>
    change({
      name: "resendInvite",
      work: () => resendInvite(o, inviteId),
      invalidate: [Q.invites(o).key],
    }),
  renewInviteLink: (o: string, inviteId: string) =>
    change({
      name: "renewInviteLink",
      work: () => renewInviteLink(o, inviteId),
      invalidate: [Q.invites(o).key, audit(o)],
    }),
  revokeInvite: (o: string, inviteId: string) =>
    change({
      name: "revokeInvite",
      work: () => revokeInvite(o, inviteId),
      optimistic: (client) =>
        patch<{ invites: Invite[] }>(client, Q.invites(o).key, (d) => ({
          invites: d.invites.filter((i) => i.id !== inviteId),
        })),
      invalidate: [Q.invites(o).key, audit(o)],
    }),

  // ---- projects and keys ----
  /** The new project and its first key go straight into the cache, so the page it opens on needs no wait. */
  createProject: async (o: string, name: string, origins: string[]) => {
    const result = await change({
      name: "createProject",
      work: () => createProject(o, name, origins),
      invalidate: [Q.projects(o).key, audit(o)],
      quiet: true,
    });
    if (result.ok) {
      const { keys, ...created } = result.data;
      const client = getQueryClient();
      client.setQueryData<Project>(Q.project(o, created.id).key, created);
      client.setQueryData(Q.keys(o, created.id).key, { keys });
      client.setQueryData<{ projects: Project[] }>(
        Q.projects(o).key,
        (d) => d && { projects: [...d.projects, created] },
      );
    }
    return result;
  },
  updateProject: (o: string, p: string, body: ProjectPatch) => {
    const status = body.status;
    const only = Object.keys(body).length === 1 && status !== undefined;
    return change({
      name: "updateProject",
      work: () => updateProject(o, p, body),
      // Pausing and resuming flip one word; a form of settings is checked by the API first.
      optimistic:
        only && status
          ? (client) => {
              const undo = [
                patch<Project>(client, Q.project(o, p).key, (x) => ({
                  ...x,
                  status,
                })),
                patch<{ projects: Project[] }>(
                  client,
                  Q.projects(o).key,
                  (d) => ({
                    projects: d.projects.map((x) =>
                      x.id === p ? { ...x, status } : x,
                    ),
                  }),
                ),
              ];
              return () => undo.forEach((fn) => fn());
            }
          : undefined,
      invalidate: [Q.project(o, p).key, Q.projects(o).key, audit(o)],
    });
  },
  createKey: async (o: string, p: string, label: string) => {
    const result = await change({
      name: "createKey",
      work: () => createKey(o, p, label),
      invalidate: [Q.keys(o, p).key, audit(o)],
      quiet: true,
    });
    if (result.ok) {
      const key = result.data;
      getQueryClient().setQueryData<{ keys: ProjectKey[] }>(
        Q.keys(o, p).key,
        (d) => d && { keys: [...d.keys, key] },
      );
    }
    return result;
  },
  revokeKey: (o: string, p: string, keyId: string) =>
    change({
      name: "revokeKey",
      work: () => revokeKey(o, p, keyId),
      optimistic: (client) =>
        patch<{ keys: ProjectKey[] }>(client, Q.keys(o, p).key, (d) => ({
          keys: d.keys.map((k) =>
            k.id === keyId
              ? { ...k, status: "revoked", revokedAt: new Date().toISOString() }
              : k,
          ),
        })),
      invalidate: [Q.keys(o, p).key, audit(o)],
    }),
  retryTicket: (o: string, s: string) =>
    change({
      name: "retryTicket",
      work: () => retryTicket(o, s),
      invalidate: [
        Q.session(o, s).key,
        ["org", o, "sessions"],
        ["org", o, "project"],
      ],
    }),
  /** The session's own read is left alone: it is gone, so refetching it would only answer 404. */
  deleteSession: (o: string, s: string) =>
    change({
      name: "deleteSession",
      work: () => deleteSession(o, s),
      invalidate: [["org", o, "sessions"], audit(o)],
    }),

  // ---- triage ----
  updateSession: (o: string, s: string, fields: TriagePatch) =>
    change({
      name: "updateSession",
      work: () => updateSession(o, s, fields),
      optimistic: (client) => triaged(client, o, [s], fields),
      invalidate: [Q.session(o, s).key, ["org", o, "sessions"], audit(o)],
    }),
  bulkUpdateSessions: (o: string, ids: string[], fields: TriagePatch) =>
    change({
      name: "bulkUpdateSessions",
      work: () => bulkUpdateSessions(o, ids, fields),
      optimistic: (client) => triaged(client, o, ids, fields),
      invalidate: [["org", o, "sessions"], ["org", o, "session"], audit(o)],
    }),

  // ---- saved views ----
  createView: (
    o: string,
    name: string,
    filter: SessionFilter,
    shared: boolean,
  ) =>
    change({
      name: "createView",
      work: () => createView(o, name, filter, shared),
      invalidate: [Q.views(o).key, audit(o)],
    }),
  updateView: (
    o: string,
    viewId: string,
    fields: { name?: string; shared?: boolean },
  ) =>
    change({
      name: "updateView",
      work: () => updateView(o, viewId, fields),
      optimistic: (client) =>
        patch<{ views: SavedView[] }>(client, Q.views(o).key, (d) => ({
          views: d.views.map((v) =>
            v.id === viewId ? { ...v, ...fields } : v,
          ),
        })),
      invalidate: [Q.views(o).key, audit(o)],
    }),
  deleteView: (o: string, viewId: string) =>
    change({
      name: "deleteView",
      work: () => deleteView(o, viewId),
      optimistic: (client) =>
        patch<{ views: SavedView[] }>(client, Q.views(o).key, (d) => ({
          views: d.views.filter((v) => v.id !== viewId),
        })),
      invalidate: [Q.views(o).key, audit(o)],
    }),

  // ---- connections: once per organisation ----
  connectLinearKey: (o: string, apiKey: string) =>
    change({
      name: "connectLinearKey",
      work: () => connectLinearKey(o, apiKey),
      invalidate: [Q.connections(o).key, audit(o)],
    }),
  connectGitHubToken: (o: string, token: string) =>
    change({
      name: "connectGitHubToken",
      work: () => connectGitHubToken(o, token),
      invalidate: [Q.connections(o).key, audit(o)],
    }),
  /** The card shows how it went (`health.lastTest`) once the refetch lands. */
  testConnection: (o: string, connectionId: string) =>
    change({
      name: "testConnection",
      work: () => testConnection(o, connectionId),
      invalidate: [Q.connections(o).key, ["org", o, "project"]],
    }),
  /** It takes the destinations sending through it away too, in every project. */
  disconnectConnection: (o: string, connectionId: string) =>
    change({
      name: "disconnectConnection",
      work: () => disconnectConnection(o, connectionId),
      invalidate: [Q.connections(o).key, ["org", o, "project"], audit(o)],
    }),

  // ---- destinations: a project's places for reports ----
  createDestination: (o: string, p: string, body: Record<string, unknown>) =>
    change({
      name: "createDestination",
      work: () => createDestination(o, p, body),
      invalidate: [...integration(o, p), Q.connections(o).key, audit(o)],
    }),
  /** The signing secret comes back once; the list is refreshed when the dialog that shows it closes. */
  createWebhook: (o: string, p: string, url: string, events: string[]) =>
    change({
      name: "createWebhook",
      work: () => createWebhook(o, p, url, events),
      invalidate: [],
    }),
  updateDestination: (
    o: string,
    p: string,
    destinationId: string,
    body: Record<string, unknown>,
  ) =>
    change({
      name: "updateDestination",
      work: () => updateDestination(o, p, destinationId, body),
      invalidate: [...integration(o, p), audit(o)],
    }),
  testDestination: (o: string, p: string, destinationId: string) =>
    change({
      name: "testDestination",
      work: () => testDestination(o, p, destinationId),
      invalidate: integration(o, p),
    }),
  /** Opens a real issue and closes it: in the delivery log as a test. */
  sendTestIssue: (o: string, p: string, destinationId: string) =>
    change({
      name: "sendTestIssue",
      work: () => sendTestIssue(o, p, destinationId),
      invalidate: integration(o, p),
    }),
  rotateSecret: (o: string, p: string, destinationId: string) =>
    change({
      name: "rotateSecret",
      work: () => rotateSecret(o, p, destinationId),
      invalidate: [],
    }),
  removeDestination: (o: string, p: string, destinationId: string) =>
    change({
      name: "removeDestination",
      work: () => removeDestination(o, p, destinationId),
      invalidate: [...integration(o, p), Q.connections(o).key, audit(o)],
    }),
  createSlack: (
    o: string,
    p: string,
    url: string,
    minSeverity: "any" | "high",
  ) =>
    change({
      name: "createSlack",
      work: () => createSlack(o, p, url, minSeverity),
      invalidate: [...integration(o, p), audit(o)],
    }),
  retryDelivery: (o: string, p: string, deliveryId: string) =>
    change({
      name: "retryDelivery",
      work: () => retryDelivery(o, p, deliveryId),
      invalidate: [Q.deliveries(o, p).key],
    }),

  // ---- comments on a session ----
  createComment: (
    o: string,
    s: string,
    body: { body: string; atMs: number | null; mentions: string[] },
  ) =>
    change({
      name: "createComment",
      work: () => createComment(o, s, body),
      invalidate: [Q.comments(o, s).key],
    }),
  updateComment: (
    o: string,
    s: string,
    commentId: string,
    body: { body?: string; mentions?: string[] },
  ) =>
    change({
      name: "updateComment",
      work: () => updateComment(o, s, commentId, body),
      invalidate: [Q.comments(o, s).key],
    }),
  deleteComment: (o: string, s: string, commentId: string) =>
    change({
      name: "deleteComment",
      work: () => deleteComment(o, s, commentId),
      optimistic: (client) =>
        patch<{ comments: Comment[] }>(client, Q.comments(o, s).key, (d) => ({
          comments: d.comments.filter((c) => c.id !== commentId),
        })),
      invalidate: [Q.comments(o, s).key],
    }),

  // ---- the signed-in member's emails ----
  setNotification: (o: string, name: NotificationSwitch, on: boolean) =>
    change({
      name: "setNotification",
      work: () => updateNotificationPrefs(o, { [name]: on }),
      optimistic: (client) =>
        patch<NotificationPreferences>(
          client,
          Q.notificationPrefs(o).key,
          (d) => ({ ...d, preferences: { ...d.preferences, [name]: on } }),
        ),
      invalidate: [Q.notificationPrefs(o).key],
    }),

  // ---- API tokens ----
  createToken: (o: string, name: string, scopes: string[], days: number) =>
    change({
      name: "createToken",
      work: () => createToken(o, name, scopes, days),
      invalidate: [Q.tokens(o).key, audit(o)],
    }),
  revokeToken: (o: string, tokenId: string) =>
    change({
      name: "revokeToken",
      work: () => revokeToken(o, tokenId),
      optimistic: (client) =>
        patch<{ tokens: ApiToken[] }>(client, Q.tokens(o).key, (d) => ({
          ...d,
          tokens: d.tokens.map((t) =>
            t.id === tokenId
              ? { ...t, status: "revoked", revokedAt: new Date().toISOString() }
              : t,
          ),
        })),
      invalidate: [Q.tokens(o).key, audit(o)],
    }),
};

/** For the flows that show a one-time secret first and refresh the list when its dialog closes. */
export const reloadIntegrations = (o: string, p: string) =>
  Promise.all(
    [...integration(o, p), audit(o)].map((queryKey) =>
      getQueryClient().invalidateQueries({ queryKey }),
    ),
  );
