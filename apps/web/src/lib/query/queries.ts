import type { QueryKey } from "@tanstack/react-query";
import type {
  ApiToken,
  TokenScope,
} from "@/app/dashboard/[orgId]/settings/tokens/actions";
import type {
  Connection,
  Delivery,
  Destination,
  Providers,
} from "@/components/integrations/types";
import type {
  AuditEvent,
  Invite,
  Me,
  Member,
  Project,
  ProjectKey,
  Role,
  SavedView,
  Session,
  SessionDetail,
  TriageCounts,
} from "@/lib/platform";
import { atLeast } from "@/lib/platform";
import type {
  Comment,
  NotificationPreferences,
  OrgStats,
  SessionFacets,
} from "@/lib/insights";
import { parseRange } from "@/lib/insights";
import type { Retention } from "@/lib/retention";
import type { Usage } from "@/lib/usage";
import {
  sessionsQuery,
  type SessionFilter,
  type SessionPage,
} from "@/lib/sessions-filter";

/** How long an answer is trusted before the next use asks again. */
const STALE = {
  /** Who you are, your organisations and projects: changed only by the person at this screen. */
  meta: 5 * 60_000,
  /** Lists other people add to. */
  list: 30_000,
  /** One thing, opened on purpose. */
  detail: 60_000,
  /** Things that move on their own (deliveries going out). */
  live: 15_000,
} as const;

/** One path segment. "." and ".." would be resolved away by fetch and re-target the call (as in lib/server/session.ts). */
export const seg = (value: string) =>
  /^\.{1,2}$/.test(value) ? "_" : encodeURIComponent(value);

/**
 * A dashboard read: its cache key, the API path it is fetched from, and how long it stays fresh. The server
 * prefetches these (lib/server/prefetch.tsx) and the browser reads and prefetches the very same ones, so
 * a page opens from the cache. Every key under an organisation starts with ["org", orgId].
 */
export type Query<T> = {
  readonly key: QueryKey;
  readonly path: string;
  readonly staleTime: number;
  /** Read a page at a time: `path` is page one, and each answer's `nextCursor` says where the next starts. */
  readonly paged?: true;
  /**
   * The role the API wants for this read: anyone below it is refused (403). The server prefetch leaves it alone for
   * them (lib/server/prefetch.tsx), since a prefetch that is refused is logged as a server error.
   */
  readonly minRole?: Role;
  /** Type only; never set. */
  readonly _type?: T;
};

/** What a paged answer must say about the rest of the list. */
export type Paged = { nextCursor: string | null };

/** `path` for the page that starts at `cursor`; the first page has none. */
export const pageUrl = (path: string, cursor?: string) =>
  cursor
    ? `${path}${path.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}`
    : path;

const query = <T>(
  key: QueryKey,
  path: string,
  staleTime: number,
  paged?: true,
  minRole?: Role,
): Query<T> => ({
  key,
  path,
  staleTime,
  ...(paged && { paged }),
  ...(minRole && { minRole }),
});

const org = (orgId: string) => `/orgs/${seg(orgId)}`;
const project = (orgId: string, projectId: string) =>
  `${org(orgId)}/projects/${seg(projectId)}`;

export const Q = {
  me: () => query<Me>(["me"], "/me", STALE.meta),
  projects: (o: string) =>
    query<{ projects: Project[] }>(
      ["org", o, "projects"],
      `${org(o)}/projects`,
      STALE.meta,
    ),
  /** The newest sessions of the organisation, for the figures on the project cards. */
  sessions: (o: string) =>
    query<{ sessions: Session[] }>(
      ["org", o, "sessions", "recent"],
      `${org(o)}/sessions`,
      STALE.list,
    ),
  /**
   * The sessions list, a page at a time. Every part of the filter is in the key, so each combination is its own
   * cache entry; the key still sits under "sessions", so one invalidation covers them all.
   */
  sessionList: (o: string, filter: SessionFilter): Query<SessionPage> => ({
    key: ["org", o, "sessions", "list", filter],
    // Read when the request is made, not when the page is built: "the last 7 days" is measured from that moment,
    // and a time read while building the page would make it a page that cannot be prepared ahead.
    get path() {
      return `${org(o)}/sessions?${sessionsQuery(filter)}`;
    },
    staleTime: STALE.list,
    paged: true,
  }),
  /** The sidebar's figures: reports still new, and open ones on the caller's plate. Under "sessions", so a triage change refreshes it. */
  triageCounts: (o: string) =>
    query<TriageCounts>(
      ["org", o, "sessions", "counts"],
      `${org(o)}/sessions/counts`,
      STALE.list,
    ),
  /** The caller's saved views and the organisation's shared ones. */
  views: (o: string) =>
    query<{ views: SavedView[] }>(
      ["org", o, "views"],
      `${org(o)}/views`,
      STALE.list,
    ),
  session: (o: string, s: string) =>
    query<SessionDetail>(
      ["org", o, "session", s],
      `${org(o)}/sessions/${seg(s)}`,
      STALE.detail,
    ),
  members: (o: string) =>
    query<{ members: Member[] }>(
      ["org", o, "members"],
      `${org(o)}/members`,
      STALE.list,
    ),
  invites: (o: string) =>
    query<{ invites: Invite[] }>(
      ["org", o, "invites"],
      `${org(o)}/invites`,
      STALE.list,
      undefined,
      "admin",
    ),
  audit: (o: string) =>
    query<{ events: AuditEvent[] }>(
      ["org", o, "audit"],
      `${org(o)}/audit`,
      STALE.list,
      undefined,
      "admin",
    ),
  /** How long the organisation keeps its sessions, and the grace period of deleting it. Admins and owners only. */
  retention: (o: string) =>
    query<Retention>(
      ["org", o, "retention"],
      `${org(o)}/retention`,
      STALE.detail,
      undefined,
      "admin",
    ),
  tokens: (o: string) =>
    query<{ tokens: ApiToken[]; scopes: TokenScope[] }>(
      ["org", o, "tokens"],
      `${org(o)}/tokens`,
      STALE.detail,
      undefined,
      "admin",
    ),
  /** The plan and a period's usage (the current one by default). Admins and owners only. */
  usage: (o: string, period?: string) =>
    query<Usage>(
      ["org", o, "usage", period ?? ""],
      `${org(o)}/usage${period ? `?period=${period}` : ""}`,
      STALE.list,
      undefined,
      "admin",
    ),
  project: (o: string, p: string) =>
    query<Project>(["org", o, "project", p], project(o, p), STALE.meta),
  keys: (o: string, p: string) =>
    query<{ keys: ProjectKey[] }>(
      ["org", o, "project", p, "keys"],
      `${project(o, p)}/keys`,
      STALE.detail,
    ),
  /** The organisation's connections to Linear and GitHub, and which connection methods this server offers. */
  connections: (o: string) =>
    query<{ connections: Connection[]; providers: Providers }>(
      ["org", o, "connections"],
      `${org(o)}/connections`,
      STALE.detail,
    ),
  integrations: (o: string, p: string) =>
    query<{ destinations: Destination[]; providers: Providers }>(
      ["org", o, "project", p, "integrations"],
      `${project(o, p)}/integrations`,
      STALE.detail,
    ),
  deliveries: (o: string, p: string) =>
    query<{ deliveries: Delivery[] }>(
      ["org", o, "project", p, "deliveries"],
      `${project(o, p)}/integrations/deliveries`,
      STALE.live,
    ),
  /** The Insights figures over the last `days`: reports per day by severity, the top pages and requests. */
  stats: (o: string, days: string, p?: string) =>
    query<OrgStats>(
      ["org", o, "insights", "stats", days, p ?? ""],
      `${org(o)}/stats?days=${days}${p ? `&project=${seg(p)}` : ""}`,
      STALE.list,
    ),
  /** The most common browsers, pages, releases and so on of the last `days`. */
  facets: (o: string, days: string, p?: string) =>
    query<SessionFacets>(
      ["org", o, "insights", "facets", days, p ?? ""],
      `${org(o)}/sessions/facets?days=${days}${p ? `&project=${seg(p)}` : ""}`,
      STALE.list,
    ),
  comments: (o: string, s: string) =>
    query<{ comments: Comment[] }>(
      ["org", o, "session", s, "comments"],
      `${org(o)}/sessions/${seg(s)}/comments`,
      STALE.list,
    ),
  /** The signed-in member's own emails: per organisation. */
  notificationPrefs: (o: string) =>
    query<NotificationPreferences>(
      ["org", o, "notifications"],
      `${org(o)}/notifications/preferences`,
      STALE.detail,
    ),
};

/** Everything a page reads, so the server can start all of it at once and a link can warm it before the click. */
export const pageQueries = {
  shell: (o: string) => [Q.me(), Q.projects(o), Q.views(o), Q.triageCounts(o)],
  projects: (o: string) => [
    Q.me(),
    Q.projects(o),
    Q.sessions(o),
    Q.connections(o),
  ],
  sessions: (o: string, filter: SessionFilter = {}) => [
    Q.me(),
    Q.projects(o),
    Q.members(o),
    Q.sessionList(o, filter),
  ],
  /** The sidebar's figures: reports still new, and open ones on the caller's plate. Under "sessions", so a triage change refreshes it. */
  triageCounts: (o: string) =>
    query<TriageCounts>(
      ["org", o, "sessions", "counts"],
      `${org(o)}/sessions/counts`,
      STALE.list,
    ),
  /** The caller's saved views and the organisation's shared ones. */
  views: (o: string) =>
    query<{ views: SavedView[] }>(
      ["org", o, "views"],
      `${org(o)}/views`,
      STALE.list,
    ),
  session: (o: string, s: string) => [
    Q.me(),
    Q.members(o),
    Q.session(o, s),
    Q.comments(o, s),
  ],
  insights: (o: string, days = "14", p?: string) => [
    Q.me(),
    Q.projects(o),
    Q.stats(o, days, p),
    Q.facets(o, days, p),
  ],
  notifications: (o: string) => [Q.me(), Q.notificationPrefs(o)],
  members: (o: string) => [Q.me(), Q.members(o), Q.invites(o)],
  settings: (o: string) => [Q.me(), Q.audit(o), Q.members(o), Q.retention(o)],
  project: (o: string, p: string) => [Q.me(), Q.project(o, p), Q.keys(o, p)],
  integrations: (o: string, p: string) => [
    Q.me(),
    Q.project(o, p),
    Q.integrations(o, p),
    Q.deliveries(o, p),
    Q.connections(o),
  ],
  connections: (o: string) => [Q.me(), Q.projects(o), Q.connections(o)],
  tokens: (o: string) => [Q.me(), Q.tokens(o)],
  usage: (o: string, period?: string) => [Q.me(), Q.usage(o, period)],
};

/**
 * Whether the server sends `q` with the page for this person (lib/server/prefetch.tsx): not a read of an
 * organisation they are not in, nor one their role there may not read. The API refuses those after the page was
 * sent, and the refusal streams to the browser as a logged server error; the browser asks itself if it shows them.
 * `me` undefined: it could not be read, and only the role-gated reads are left out.
 */
export function prefetchable(q: Query<unknown>, me: Me | undefined): boolean {
  if (!me || q.key[0] !== "org") return !q.minRole;
  const role = me.orgs.find((org) => org.id === q.key[1])?.role;
  return !!role && (!q.minRole || atLeast(role, q.minRole));
}

/** The page behind a dashboard link, for warming its data on hover or focus. Unknown links return nothing. */
export function queriesForHref(href: string): Query<unknown>[] {
  const [, dash, orgId, section, id, sub] = href.split("?")[0]!.split("/");
  if (dash !== "dashboard" || !orgId) return [];
  switch (section) {
    case undefined:
      return pageQueries.projects(orgId);
    case "sessions":
      return id ? pageQueries.session(orgId, id) : pageQueries.sessions(orgId);
    case "members":
      return pageQueries.members(orgId);
    case "insights": {
      // The range and project of the link, read as the page reads them.
      const query = new URLSearchParams(href.split("?")[1] ?? "");
      const project = query.get("project") ?? "";
      return pageQueries.insights(
        orgId,
        parseRange(query.get("days")),
        READABLE_PARAMS.project?.test(project) ? project : undefined,
      );
    }
    case "settings":
      return id === "tokens"
        ? pageQueries.tokens(orgId)
        : id === "usage"
          ? pageQueries.usage(orgId)
          : id === "integrations"
            ? pageQueries.connections(orgId)
            : id === "notifications"
              ? pageQueries.notifications(orgId)
              : pageQueries.settings(orgId);
    case "projects":
      if (!id) return [];
      return sub === "integrations"
        ? pageQueries.integrations(orgId, id)
        : pageQueries.project(orgId, id);
    default:
      return [];
  }
}

/**
 * The API reads the browser may ask for through /api/bff/v1: the ones above, nothing else. The site adds the
 * user's token, so an open pass-through would hand a script on the page every route.
 */
const ID = "[A-Za-z0-9][A-Za-z0-9_-]{0,63}";
export const READABLE: readonly RegExp[] = [
  /^\/me$/,
  new RegExp(
    `^/orgs/${ID}/(projects|members|invites|audit|tokens|connections|views|retention|usage)$`,
  ),
  new RegExp(`^/orgs/${ID}/sessions(/${ID})?$`),
  new RegExp(`^/orgs/${ID}/sessions/${ID}/comments$`),
  new RegExp(`^/orgs/${ID}/(stats|notifications/preferences)$`),
  new RegExp(
    `^/orgs/${ID}/projects/${ID}(/keys|/integrations|/integrations/deliveries)?$`,
  ),
];

/**
 * The query-string keys a read may carry, each with the shape it must have: the sessions list's filters and
 * paging, and the Insights range. The API checks them again; this keeps what the site forwards plain.
 */
const WHEN = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$/;
const FACET_VALUE = /^\P{Cc}{1,200}$/u;
export const READABLE_PARAMS: Readonly<Record<string, RegExp>> = {
  project: new RegExp(`^${ID}$`),
  status: /^(active|ended|abandoned)$/,
  triage: /^(new|triaged|in_progress|resolved|ignored|open)$/,
  assignee: new RegExp(`^${ID}$`),
  priority: /^(urgent|high|medium|low|none)$/,
  q: /^\P{Cc}{1,100}$/u,
  from: WHEN,
  to: WHEN,
  order: /^(asc|desc)$/,
  limit: /^\d{1,3}$/,
  cursor: /^[A-Za-z0-9_-]{1,200}$/,
  days: /^\d{1,2}$/,
  period: /^\d{4}-(0[1-9]|1[0-2])$/,
  browser: FACET_VALUE,
  os: FACET_VALUE,
  device: FACET_VALUE,
  release: FACET_VALUE,
  environment: FACET_VALUE,
  page: FACET_VALUE,
  user: FACET_VALUE,
  account: FACET_VALUE,
};
