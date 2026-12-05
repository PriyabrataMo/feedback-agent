"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import {
  BarChart3,
  BookOpen,
  Check,
  ChevronRight,
  ChevronsUpDown,
  FolderKanban,
  Keyboard,
  LogOut,
  Menu,
  PlayCircle,
  Plus,
  Search,
  Settings,
  Users,
  X,
} from "lucide-react";
import { cn } from "@/lib/cn";
import { signOut } from "@/app/actions";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import {
  plainKey,
  setOneKeyShortcuts,
  useOneKeyShortcuts,
} from "@/components/app/keys";
import { CommandCenter } from "@/components/app/command-palette";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { INBOX, ViewsNav } from "@/components/app/saved-views";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { buildCrumbs } from "@/lib/crumbs";
import { LAST_ORG_COOKIE } from "@/lib/last-org";
import type { OrgSummary, User } from "@/lib/platform";
import { keepOnlyOrg, signingOut } from "@/lib/query/client";
import { useApi, useOrg, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { filterHref, parseFilter } from "@/lib/sessions-filter";
import { fresh } from "@/lib/stale-build";

type ProjectLink = { id: string; name: string };

const initials = (value: string) =>
  value
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("") || "?";

const focusRing =
  "outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset";

function OrgTile({ name }: { name: string }) {
  return (
    <span
      aria-hidden="true"
      className="grid size-8 shrink-0 place-items-center rounded-[4px] bg-primary text-xs font-bold text-primary-foreground"
    >
      {initials(name)}
    </span>
  );
}

export function OrgSwitcher({
  orgs,
  current,
}: {
  orgs: OrgSummary[];
  current: OrgSummary;
}) {
  const hint = useId();
  return (
    <DropdownMenu>
      <span id={hint} hidden>
        Switch organisation
      </span>
      <DropdownMenuTrigger
        // Named by what it shows (the organisation and your role), so speech input can say it (WCAG 2.5.3).
        aria-describedby={hint}
        className={cn(
          "flex w-full min-w-0 items-center gap-2.5 rounded-md px-2 py-2 text-left hover:bg-muted",
          focusRing,
        )}
      >
        <OrgTile name={current.name} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-body font-semibold">
            {current.name}
          </span>
          <span className="block text-sm text-muted-foreground capitalize">
            {current.role}
          </span>
        </span>
        <ChevronsUpDown
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground"
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-60">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Organisations</DropdownMenuLabel>
          {orgs.map((org) => (
            <DropdownMenuItem
              key={org.id}
              render={
                <Link
                  href={`/dashboard/${org.id}`}
                  onClick={() => keepOnlyOrg(org.id)}
                />
              }
            >
              <span className="min-w-0 flex-1 truncate">{org.name}</span>
              {org.id === current.id && <Check aria-hidden="true" />}
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem render={<Link href="/onboarding" />}>
          <Plus aria-hidden="true" />
          New organisation
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function useNav(orgId: string) {
  const pathname = usePathname();
  const base = `/dashboard/${orgId}`;
  const rest = pathname.startsWith(base) ? pathname.slice(base.length) : null;
  const links = [
    {
      href: base,
      label: "Projects",
      icon: FolderKanban,
      match: [""],
    },
    {
      href: `${base}/sessions`,
      label: "Sessions",
      icon: PlayCircle,
      match: ["/sessions"],
    },
    {
      href: `${base}/insights`,
      label: "Insights",
      icon: BarChart3,
      match: ["/insights"],
    },
    {
      href: `${base}/members`,
      label: "Members",
      icon: Users,
      match: ["/members"],
    },
    {
      href: `${base}/settings`,
      label: "Settings",
      icon: Settings,
      match: ["/settings"],
    },
  ].map((link) => ({
    ...link,
    active:
      rest !== null &&
      link.match.some((m) => (m === "" ? rest === "" : rest.startsWith(m))),
  }));
  return { base, rest, links };
}

function NavItem({
  href,
  active,
  children,
}: {
  href: string;
  active?: boolean;
  children: React.ReactNode;
}) {
  return (
    <PrefetchLink
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex min-w-0 items-center gap-3 rounded-md px-2.5 py-2 text-body font-medium",
        focusRing,
        active
          ? "bg-accent text-accent-foreground before:absolute before:inset-y-2 before:left-0 before:w-[3px] before:rounded-full before:bg-primary"
          : "text-foreground/85 hover:bg-muted hover:text-foreground",
      )}
    >
      {children}
    </PrefetchLink>
  );
}

export function SideNav({
  orgId,
  projects,
}: {
  orgId: string;
  projects: ProjectLink[];
}) {
  const { base, rest, links } = useNav(orgId);
  return (
    <nav aria-label="Organisation" className="flex flex-col gap-6">
      <ul className="flex flex-col gap-0.5">
        {links.map(({ href, label, icon: Icon, active }) => (
          <li key={href}>
            <NavItem href={href} active={active}>
              <Icon aria-hidden="true" className="size-[18px] shrink-0" />
              {label}
            </NavItem>
          </li>
        ))}
      </ul>
      <ViewsNav orgId={orgId} />
      {projects.length > 0 && (
        <div>
          <h2 className="px-2.5 pb-1.5 text-caption font-semibold tracking-wide text-muted-foreground uppercase">
            Your projects
          </h2>
          <ul className="flex flex-col gap-0.5">
            {projects.map((project) => (
              <li key={project.id}>
                <NavItem
                  href={`${base}/projects/${project.id}`}
                  active={rest === `/projects/${project.id}`}
                >
                  <span
                    aria-hidden="true"
                    className="grid size-6 shrink-0 place-items-center rounded-[3px] bg-lz-blue text-xs font-bold text-lz-blue-fg"
                  >
                    {initials(project.name).slice(0, 1)}
                  </span>
                  <span className="truncate">{project.name}</span>
                </NavItem>
              </li>
            ))}
          </ul>
        </div>
      )}
      <ul>
        <li>
          <NavItem href="/docs">
            <BookOpen aria-hidden="true" className="size-[18px] shrink-0" />
            Docs
          </NavItem>
        </li>
      </ul>
    </nav>
  );
}

/** Small screens: the sidebar's links in a menu. */
export function MobileNav({
  orgId,
  projects,
}: {
  orgId: string;
  projects: ProjectLink[];
}) {
  const { base, links } = useNav(orgId);
  const { views } = useApi(Q.views(orgId));
  const triage = [
    ...INBOX.map(({ label, filter }) => ({ id: label, name: label, filter })),
    ...views,
  ];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label="Open navigation"
        className={cn(
          "grid size-9 place-items-center rounded-md hover:bg-muted md:hidden",
          focusRing,
        )}
      >
        <Menu aria-hidden="true" className="size-5" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-60">
        {links.map(({ href, label, icon: Icon }) => (
          <DropdownMenuItem key={href} render={<Link href={href} />}>
            <Icon aria-hidden="true" />
            {label}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>Triage and views</DropdownMenuLabel>
          {triage.map((view) => (
            <DropdownMenuItem
              key={view.id}
              render={<Link href={filterHref(orgId, view.filter)} />}
            >
              <span className="truncate">{view.name}</span>
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
        {projects.length > 0 && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuLabel>Your projects</DropdownMenuLabel>
              {projects.map((project) => (
                <DropdownMenuItem
                  key={project.id}
                  render={<Link href={`${base}/projects/${project.id}`} />}
                >
                  <span className="truncate">{project.name}</span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Breadcrumbs({
  org,
  projects,
}: {
  org: { id: string; name: string };
  projects: ProjectLink[];
}) {
  const { rest } = useNav(org.id);
  const crumbs = buildCrumbs(org, rest, projects);
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex min-w-0 items-center gap-1 text-body">
        {crumbs.map((crumb, i) => {
          const last = i === crumbs.length - 1;
          return (
            <li
              key={i}
              className={cn(
                "flex min-w-0 items-center gap-1",
                i === 0 && "hidden sm:flex",
              )}
            >
              {last || !crumb.href ? (
                <span
                  aria-current={last ? "page" : undefined}
                  className="truncate font-semibold"
                >
                  {crumb.label}
                </span>
              ) : (
                <Link
                  href={crumb.href}
                  className="truncate rounded-sm text-muted-foreground hover:text-foreground hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                >
                  {crumb.label}
                </Link>
              )}
              {!last && (
                <ChevronRight
                  aria-hidden="true"
                  className="size-4 shrink-0 text-muted-foreground"
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/**
 * Searches the sessions list (a plain GET form, so it works before hydration too). It shows what the address
 * holds, takes the "/" key, and below the lg breakpoint is an icon that opens the box over the top bar.
 */
export function SearchBox({ orgId }: { orgId: string }) {
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  // The filters in the address travel with the search (hidden fields: it is still a plain form), so a search
  // narrows the list that is on screen instead of starting over.
  const { facets, ...filter } = parseFilter((name) => params.get(name));
  const kept: [string, string][] = [
    ...Object.entries(filter),
    ...Object.entries(facets ?? {}),
  ].filter(
    (entry): entry is [string, string] =>
      entry[0] !== "q" && typeof entry[1] === "string",
  );
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const slash = useOneKeyShortcuts();

  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);
  useEffect(() => {
    if (!slash) return;
    function onKey(event: KeyboardEvent) {
      if (event.key !== "/" || !plainKey(event)) return;
      event.preventDefault();
      setOpen(true);
      input.current?.focus();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [slash]);

  return (
    <>
      <button
        type="button"
        aria-label="Search sessions"
        onClick={() => setOpen(true)}
        className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring lg:hidden"
      >
        <Search aria-hidden="true" className="size-[18px]" />
      </button>
      <form
        role="search"
        action={`/dashboard/${orgId}/sessions`}
        onKeyDown={(event) => event.key === "Escape" && setOpen(false)}
        className={cn(
          "items-center gap-2 lg:relative lg:flex lg:w-72",
          open
            ? "absolute inset-0 z-10 flex bg-background px-4 sm:px-6"
            : "hidden",
        )}
      >
        {kept.map(([name, value]) => (
          <input key={name} type="hidden" name={name} value={value} />
        ))}
        <label htmlFor="global-search" className="sr-only">
          Search sessions
        </label>
        <span className="relative min-w-0 flex-1">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <input
            // A new address (Clear, another search) replaces what was typed.
            key={q}
            ref={input}
            id="global-search"
            name="q"
            aria-keyshortcuts={slash ? "/" : undefined}
            type="search"
            defaultValue={q}
            placeholder="Search sessions"
            autoComplete="off"
            className="h-9 w-full rounded-md border border-input bg-background pr-8 pl-8 text-sm outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring"
          />
          <kbd
            aria-hidden="true"
            className={cn(
              "pointer-events-none absolute top-1/2 right-2 hidden -translate-y-1/2 rounded border border-border px-1.5 text-xs text-muted-foreground",
              slash && "lg:block",
            )}
          >
            /
          </kbd>
        </span>
        <button
          type="button"
          aria-label="Close search"
          onClick={() => setOpen(false)}
          className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring lg:hidden"
        >
          <X aria-hidden="true" className="size-[18px]" />
        </button>
      </form>
    </>
  );
}

export function UserMenu({ user }: { user: User }) {
  const shown = user.name || user.email;
  const oneKey = useOneKeyShortcuts();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        // Without a picture the button shows initials, so its name starts with them (WCAG 2.5.3).
        aria-label={
          user.pictureUrl
            ? `Account menu for ${shown}`
            : `${initials(shown)}, account menu for ${shown}`
        }
        className="rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
      >
        <Avatar>
          {user.pictureUrl && (
            <AvatarImage
              src={user.pictureUrl}
              alt=""
              referrerPolicy="no-referrer"
            />
          )}
          <AvatarFallback className="bg-primary text-sm font-semibold text-primary-foreground">
            {initials(shown)}
          </AvatarFallback>
        </Avatar>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-64">
        <div className="px-2 py-2">
          <p className="truncate text-body font-semibold">{shown}</p>
          {user.name && (
            <p className="truncate text-sm text-muted-foreground">
              {user.email}
            </p>
          )}
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => setOneKeyShortcuts(!oneKey)}>
          <Keyboard aria-hidden="true" />
          {oneKey
            ? "Turn off single-key shortcuts"
            : "Turn on single-key shortcuts"}
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={() => {
            signingOut();
            void fresh(signOut)();
          }}
        >
          <LogOut aria-hidden="true" />
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The left column: organisation, its status, the navigation. Reads who you are and the projects from the cache. */
export function Sidebar({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const projects = useProjects(org.id);
  return (
    <>
      <OrgSwitcher orgs={me.orgs} current={org} />
      {org.status === "suspended" && (
        <p
          role="status"
          className="rounded-md bg-lz-red px-3 py-2 text-sm font-medium text-lz-red-fg"
        >
          This organisation is suspended. Its widgets do not accept reports.
        </p>
      )}
      <SideNav orgId={org.id} projects={projects} />
    </>
  );
}

/** Remembers the organisation you are in, so /dashboard opens it next time (app/dashboard/page.tsx). */
function useRememberOrg(orgId: string) {
  useEffect(() => {
    const secure = location.protocol === "https:" ? "; secure" : "";
    document.cookie = `${LAST_ORG_COOKIE}=${orgId}; path=/; max-age=31536000; samesite=lax${secure}`;
  }, [orgId]);
}

/** The top bar: navigation on small screens, breadcrumbs, search, theme and the account menu. */
export function TopBar({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const projects = useProjects(org.id);
  useRememberOrg(org.id);
  return (
    <>
      <MobileNav orgId={org.id} projects={projects} />
      <Breadcrumbs org={org} projects={projects} />
      <div className="ml-auto flex items-center gap-2">
        <SearchBox orgId={org.id} />
        <CommandCenter orgId={org.id} />
        <ThemeToggle className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&_svg]:size-[18px]" />
        <UserMenu user={me.user} />
      </div>
    </>
  );
}
