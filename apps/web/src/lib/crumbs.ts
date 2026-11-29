export type Crumb = { label: string; href?: string };

const SECTION: Record<string, string> = {
  "": "Projects",
  projects: "Projects",
  sessions: "Sessions",
  insights: "Insights",
  members: "Members",
  settings: "Settings",
};

/** The trail above a page. `rest` is the path under /dashboard/<org>; every crumb but the last is a link. */
export function buildCrumbs(
  org: { id: string; name: string },
  rest: string | null,
  projects: { id: string; name: string }[],
): Crumb[] {
  const base = `/dashboard/${org.id}`;
  const [section = "", id, sub] = (rest ?? "").split("/").filter(Boolean);
  const crumbs: Crumb[] = [
    { label: org.name, href: base },
    {
      label: SECTION[section] ?? "Projects",
      href: section && section !== "projects" ? `${base}/${section}` : base,
    },
  ];
  if (section === "settings" && id === "tokens") {
    crumbs.push({ label: "API tokens" });
  } else if (section === "settings" && id === "integrations") {
    crumbs.push({ label: "Integrations" });
  } else if (section === "settings" && id === "notifications") {
    crumbs.push({ label: "Notifications" });
  } else if (section === "projects" && id) {
    const label = projects.find((p) => p.id === id)?.name ?? "Project";
    if (sub === "integrations") {
      crumbs.push(
        { label, href: `${base}/projects/${id}` },
        { label: "Integrations" },
      );
    } else crumbs.push({ label });
  } else if (section === "sessions" && id) {
    crumbs.push({
      label: `Session ${id.replace(/^ses_/, "").slice(0, 6).toUpperCase()}`,
    });
  }
  return crumbs;
}
