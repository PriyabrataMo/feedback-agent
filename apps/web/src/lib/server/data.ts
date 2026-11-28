import "server-only";

import { cache } from "react";
import { headers } from "next/headers";
import { notFound } from "next/navigation";
import type { Me, OrgSummary, Project, Session } from "@/lib/platform";
import { envUrl, load, seg } from "./session";

/** The signed-in user and their organisations, fetched once per request however many components ask. */
export const getMe = cache(() => load<Me>("/me"));

/** An organisation's projects, shared by the sidebar and the page in one request. */
export const getProjects = cache((orgId: string) =>
  load<{ projects: Project[] }>(`/orgs/${seg(orgId)}/projects`).then(
    (r) => r.projects,
  ),
);

/** An organisation's recent sessions, optionally for one project. */
export const getSessions = cache((orgId: string, projectId?: string) =>
  load<{ sessions: Session[] }>(
    `/orgs/${seg(orgId)}/sessions${projectId ? `?project=${seg(projectId)}` : ""}`,
  ).then((r) => r.sessions),
);

/** The organisation in the URL, as the caller sees it. An org they are not in is the 404 page. */
export async function orgContext(
  orgId: string,
): Promise<{ me: Me; org: OrgSummary }> {
  const me = await getMe();
  const org = me.orgs.find((candidate) => candidate.id === orgId);
  if (!org) notFound();
  return { me, org };
}

/** Where this dashboard is served from: the origin customers load the SDK from. */
export async function publicOrigin(): Promise<string> {
  const fixed = process.env.APP_URL?.replace(/\/+$/, "");
  if (fixed) return fixed;
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host") ?? "localhost:3000";
  const proto =
    h.get("x-forwarded-proto") ??
    (host.startsWith("localhost") ? "http" : "https");
  return `${proto}://${host}`;
}

/** The API origin the SDK talks to from a customer's page (must be reachable from browsers). */
export const publicApiUrl = () =>
  envUrl("PUBLIC_API_URL", "NEXT_PUBLIC_API_URL");
