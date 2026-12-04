"use client";

import { useState, useTransition } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Bookmark, Ellipsis, Inbox, UserRound, Users } from "lucide-react";
import { cn } from "@/lib/cn";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { Field } from "@/components/app/field";
import { useHydrated } from "@/components/app/until-hydrated";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { atLeast, type SavedView } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import {
  filterHref,
  parseFilter,
  sameFilter,
  type SessionFilter,
} from "@/lib/sessions-filter";

const MAX_NAME = 60;
const focusRing =
  "outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset";

/** The filter in the address while the sessions list is open; null on any other page. */
function useOpenFilter(orgId: string): SessionFilter | null {
  const pathname = usePathname();
  const params = useSearchParams();
  return pathname === `/dashboard/${orgId}/sessions`
    ? parseFilter((name) => params.get(name))
    : null;
}

/** The two built-in views of the triage inbox, with how many sessions each holds. */
export const INBOX: {
  label: string;
  filter: SessionFilter;
  count: "new" | "mine";
}[] = [
  { label: "New reports", filter: { triage: "new" }, count: "new" },
  {
    label: "Assigned to me",
    filter: { assignee: "me", triage: "open" },
    count: "mine",
  },
];

/** A name for the current filter: the dialog the "Save view" button opens, also used to rename one. */
function NameDialog({
  open,
  onOpenChange,
  title,
  description,
  action,
  pendingLabel,
  initial = "",
  withShare,
  onSave,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  action: string;
  pendingLabel: string;
  initial?: string;
  withShare?: boolean;
  onSave: (
    name: string,
    shared: boolean,
  ) => Promise<{ ok: true } | { ok: false; error: string }>;
}) {
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name") ?? "").trim();
    if (!name) return setError("Give the view a name.");
    setError(null);
    start(async () => {
      const result = await onSave(name, form.get("shared") === "on");
      if (!result.ok) return setError(result.error);
      onOpenChange(false);
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next);
        if (!next) setError(null);
      }}
    >
      <DialogContent>
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          <Field id="view-name" label="Name" error={error}>
            {(control) => (
              <Input
                {...control}
                name="name"
                required
                maxLength={MAX_NAME}
                defaultValue={initial}
                placeholder="Urgent, still new"
                autoComplete="off"
              />
            )}
          </Field>
          {withShare && (
            <label className="flex items-start gap-2.5">
              <input
                type="checkbox"
                name="shared"
                className="mt-1 size-4 shrink-0 accent-primary"
              />
              <span>
                Share with everyone in the organisation
                <span className="block text-caption text-muted-foreground">
                  Otherwise only you see it.
                </span>
              </span>
            </label>
          )}
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={pending}>
              {pending ? pendingLabel : action}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Next to the filters while the list is narrowed: keeps them under a name in the sidebar. Members and up. */
export function SaveViewButton({
  orgId,
  filter,
}: {
  orgId: string;
  filter: SessionFilter;
}) {
  const { org } = useOrg(orgId);
  const ready = useHydrated();
  const [open, setOpen] = useState(false);
  if (!atLeast(org.role, "member")) return null;
  return (
    <>
      <Button variant="outline" disabled={!ready} onClick={() => setOpen(true)}>
        <Bookmark aria-hidden="true" />
        Save view
      </Button>
      <NameDialog
        open={open}
        onOpenChange={setOpen}
        title="Save view"
        description="Keeps these filters under a name in the sidebar, one click away."
        action="Save view"
        pendingLabel="Saving…"
        withShare
        onSave={async (name, shared) => {
          const result = await changes.createView(orgId, name, filter, shared);
          if (result.ok)
            toast.success(shared ? "View saved and shared" : "View saved");
          return result;
        }}
      />
    </>
  );
}

/** A saved view in the sidebar: its link, and a menu for what the caller may do with it. */
function ViewItem({
  orgId,
  view,
  active,
  admin,
}: {
  orgId: string;
  view: SavedView;
  active: boolean;
  admin: boolean;
}) {
  const [dialog, setDialog] = useState<"rename" | "delete" | null>(null);
  const [pending, start] = useTransition();
  const canDelete = view.mine || (admin && view.shared);
  const canUnshare = !view.mine && admin && view.shared;

  async function share(shared: boolean) {
    const result = await changes.updateView(orgId, view.id, { shared });
    if (!result.ok) toast.error(result.error);
    else toast.success(shared ? "View shared" : "View made private");
  }

  return (
    <li className="group/view relative flex items-center">
      <PrefetchLink
        href={filterHref(orgId, view.filter)}
        aria-current={active ? "page" : undefined}
        className={cn(
          "relative flex min-w-0 flex-1 items-center gap-3 rounded-md py-2 pr-9 pl-2.5 text-body font-medium",
          focusRing,
          active
            ? "bg-accent text-accent-foreground before:absolute before:inset-y-2 before:left-0 before:w-[3px] before:rounded-full before:bg-primary"
            : "text-foreground/85 hover:bg-muted hover:text-foreground",
        )}
      >
        {view.shared ? (
          <Users aria-hidden="true" className="size-[18px] shrink-0" />
        ) : (
          <Bookmark aria-hidden="true" className="size-[18px] shrink-0" />
        )}
        <span className="truncate">{view.name}</span>
      </PrefetchLink>
      {(view.mine || canDelete) && (
        <DropdownMenu>
          <DropdownMenuTrigger
            aria-label={`Options for ${view.name}`}
            className={cn(
              "absolute right-1 grid size-7 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground max-sm:size-11",
              focusRing,
            )}
          >
            <Ellipsis aria-hidden="true" className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-auto min-w-56">
            {view.mine && (
              <DropdownMenuItem onClick={() => setDialog("rename")}>
                Rename
              </DropdownMenuItem>
            )}
            {view.mine && (
              <DropdownMenuItem onClick={() => void share(!view.shared)}>
                {view.shared ? "Make private" : "Share with the organisation"}
              </DropdownMenuItem>
            )}
            {canUnshare && (
              <DropdownMenuItem onClick={() => void share(false)}>
                Remove from shared views
              </DropdownMenuItem>
            )}
            {canDelete && (
              <DropdownMenuItem
                variant="destructive"
                onClick={() => setDialog("delete")}
              >
                Delete
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <NameDialog
        open={dialog === "rename"}
        onOpenChange={(open) => setDialog(open ? "rename" : null)}
        title="Rename view"
        description="The filters stay as they are."
        action="Rename"
        pendingLabel="Renaming…"
        initial={view.name}
        onSave={async (name) => {
          const result = await changes.updateView(orgId, view.id, { name });
          if (result.ok) toast.success("View renamed");
          return result;
        }}
      />
      <Dialog
        open={dialog === "delete"}
        onOpenChange={(open) => setDialog(open ? "delete" : null)}
      >
        <DialogContent showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>Delete “{view.name}”?</DialogTitle>
            <DialogDescription>
              {view.shared
                ? "It goes for everyone in the organisation. The sessions it showed stay."
                : "The sessions it showed stay."}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>
              Cancel
            </DialogClose>
            <Button
              variant="destructive-outline"
              disabled={pending}
              onClick={() =>
                start(async () => {
                  const result = await changes.deleteView(orgId, view.id);
                  if (!result.ok) return void toast.error(result.error);
                  setDialog(null);
                  toast.success("View deleted");
                })
              }
            >
              {pending ? "Deleting…" : "Delete view"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </li>
  );
}

const heading =
  "px-2.5 pb-1.5 text-caption font-semibold tracking-wide text-muted-foreground uppercase";

/**
 * The sidebar's triage section: the inbox (new reports, and the open ones assigned to you, each with its count),
 * then your saved views and the ones shared with the organisation. A view is a link to the list with its filters;
 * it is marked current when the address holds exactly them.
 */
export function ViewsNav({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  const { views } = useApi(Q.views(orgId));
  const counts = useApi(Q.triageCounts(orgId));
  const open = useOpenFilter(orgId);
  const admin = atLeast(org.role, "admin");
  const mine = views.filter((v) => v.mine);
  const shared = views.filter((v) => !v.mine);
  const current = (f: SessionFilter) => open !== null && sameFilter(open, f);
  const figure = (n: number) =>
    n >= 1000 && counts.capped ? "999+" : String(n);

  return (
    <>
      <div>
        <h2 className={heading}>Triage</h2>
        <ul className="flex flex-col gap-0.5">
          {INBOX.map(({ label, filter, count }) => (
            <li key={label}>
              <PrefetchLink
                href={filterHref(orgId, filter)}
                aria-current={current(filter) ? "page" : undefined}
                className={cn(
                  "relative flex min-w-0 items-center gap-3 rounded-md px-2.5 py-2 text-body font-medium",
                  focusRing,
                  current(filter)
                    ? "bg-accent text-accent-foreground before:absolute before:inset-y-2 before:left-0 before:w-[3px] before:rounded-full before:bg-primary"
                    : "text-foreground/85 hover:bg-muted hover:text-foreground",
                )}
              >
                {count === "new" ? (
                  <Inbox aria-hidden="true" className="size-[18px] shrink-0" />
                ) : (
                  <UserRound
                    aria-hidden="true"
                    className="size-[18px] shrink-0"
                  />
                )}
                <span className="min-w-0 flex-1 truncate">{label}</span>
                {counts[count] > 0 && (
                  <span className="rounded-[4px] bg-muted px-1.5 text-caption font-semibold text-muted-foreground tabular-nums">
                    {figure(counts[count])}
                  </span>
                )}
              </PrefetchLink>
            </li>
          ))}
        </ul>
      </div>
      <div>
        <h2 className={heading}>Your views</h2>
        {mine.length === 0 ? (
          <p className="px-2.5 text-caption text-muted-foreground">
            Filter the sessions list, then choose Save view.
          </p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {mine.map((view) => (
              <ViewItem
                key={view.id}
                orgId={orgId}
                view={view}
                active={current(view.filter)}
                admin={admin}
              />
            ))}
          </ul>
        )}
      </div>
      {shared.length > 0 && (
        <div>
          <h2 className={heading}>Shared views</h2>
          <ul className="flex flex-col gap-0.5">
            {shared.map((view) => (
              <ViewItem
                key={view.id}
                orgId={orgId}
                view={view}
                active={current(view.filter)}
                admin={admin}
              />
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
