"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  Check,
  ChevronsUpDown,
  FolderKanban,
  LogOut,
  PlayCircle,
  Plus,
  Settings,
  Users,
} from "lucide-react";
import { cn } from "cn";
import { signOut } from "@/app/actions";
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
import type { OrgSummary, User } from "@/lib/platform";

const initials = (value: string) =>
  value
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("") || "?";

export function OrgSwitcher({
  orgs,
  current,
}: {
  orgs: OrgSummary[];
  current: OrgSummary;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label="Switch organisation"
        className="flex w-full min-w-0 items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <span
          aria-hidden="true"
          className="grid size-6 shrink-0 place-items-center rounded-md bg-primary text-[0.65rem] font-bold text-primary-foreground"
        >
          {initials(current.name)}
        </span>
        <span className="min-w-0 flex-1 truncate font-medium">
          {current.name}
        </span>
        <ChevronsUpDown
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground"
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-56">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Organisations</DropdownMenuLabel>
          {orgs.map((org) => (
            <DropdownMenuItem
              key={org.id}
              render={<Link href={`/dashboard/${org.id}`} />}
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

export function NavLinks({ orgId }: { orgId: string }) {
  const pathname = usePathname();
  const base = `/dashboard/${orgId}`;
  const links = [
    {
      href: base,
      label: "Projects",
      icon: FolderKanban,
      match: ["", "/projects"],
    },
    {
      href: `${base}/sessions`,
      label: "Sessions",
      icon: PlayCircle,
      match: ["/sessions"],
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
  ];
  const rest = pathname.startsWith(base) ? pathname.slice(base.length) : null;
  return (
    <nav
      aria-label="Organisation"
      className="flex gap-1 overflow-x-auto md:flex-col md:overflow-visible"
    >
      {links.map(({ href, label, icon: Icon, match }) => {
        const active =
          rest !== null &&
          match.some((m) => (m === "" ? rest === "" : rest.startsWith(m)));
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex shrink-0 items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
              active
                ? "bg-accent text-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <Icon aria-hidden="true" className="size-4" />
            {label}
          </Link>
        );
      })}
      <Link
        href="/docs"
        className="flex shrink-0 items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <BookOpen aria-hidden="true" className="size-4" />
        Docs
      </Link>
    </nav>
  );
}

export function UserMenu({ user }: { user: User }) {
  const shown = user.name || user.email;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label="Account menu"
        className="flex w-full min-w-0 items-center gap-2.5 rounded-lg px-2 py-1.5 text-left outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <Avatar size="sm">
          {user.pictureUrl && (
            <AvatarImage
              src={user.pictureUrl}
              alt=""
              referrerPolicy="no-referrer"
            />
          )}
          <AvatarFallback>{initials(shown)}</AvatarFallback>
        </Avatar>
        <span className="hidden min-w-0 flex-1 md:block">
          <span className="block truncate text-sm font-medium">{shown}</span>
          {user.name && (
            <span className="block truncate text-xs text-muted-foreground">
              {user.email}
            </span>
          )}
        </span>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuGroup>
          <DropdownMenuLabel className="truncate">
            {user.email}
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => void signOut()}>
          <LogOut aria-hidden="true" />
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
