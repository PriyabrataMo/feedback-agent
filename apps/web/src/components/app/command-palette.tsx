"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { toast } from "sonner";
import {
  BookOpen,
  Bookmark,
  Command as CommandIcon,
  FolderKanban,
  Inbox,
  Keyboard,
  KeyRound,
  PlayCircle,
  Plug,
  Search,
  Settings,
  UserRound,
  Users,
} from "lucide-react";
import { plainKey, useOneKeyShortcuts } from "@/components/app/keys";
import { INBOX } from "@/components/app/saved-views";
import {
  PriorityIcon,
  STATE_OPTIONS,
  StateIcon,
  triageDone,
} from "@/components/app/triage";
import {
  Command,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from "@/components/ui/command";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { atLeast, type TriagePatch } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi, useOrg, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { titleOf } from "@/lib/session-text";
import { filterHref } from "@/lib/sessions-filter";
import { PRIORITIES, PRIORITY_LABEL } from "@/lib/triage";

/** `g` then one of these goes to that page, as in Gmail, GitHub and Linear. */
const GO: Record<string, { label: string; path: string }> = {
  s: { label: "Sessions", path: "/sessions" },
  p: { label: "Projects", path: "" },
  m: { label: "Members", path: "/members" },
  t: { label: "Settings", path: "/settings" },
};
const SEQUENCE_MS = 1500;

/** What the help sheet lists. Single-key ones are off when the person turned them off. */
const SHORTCUTS: { group: string; keys: [string[], string][] }[] = [
  {
    group: "Everywhere",
    keys: [
      [["⌘ K", "Ctrl K"], "Open the command menu"],
      [["/"], "Search sessions"],
      [["?"], "Show these shortcuts"],
      [["g", "s"], "Go to sessions"],
      [["g", "p"], "Go to projects"],
      [["g", "m"], "Go to members"],
      [["g", "t"], "Go to settings"],
    ],
  },
  {
    group: "Sessions list",
    keys: [
      [["j"], "Next session"],
      [["k"], "Previous session"],
      [["Enter"], "Open it"],
      [["x"], "Select it"],
      [["Esc"], "Clear the selection"],
      [["1 – 5"], "Set the state of the selection"],
      [["e"], "Resolve the selection"],
      [["i"], "Assign the selection to me"],
    ],
  },
  {
    group: "A session",
    keys: [
      [
        ["1 – 5"],
        "Set the state: new, triaged, in progress, resolved, ignored",
      ],
      [["s"], "Choose the state"],
      [["p"], "Choose the priority"],
      [["a"], "Choose the assignee"],
      [["i"], "Assign it to me"],
      [["e"], "Resolve it"],
    ],
  },
];

function Keys({ keys }: { keys: string[] }) {
  // "⌘ K" / "Ctrl K" are alternatives; "g" "s" is a sequence.
  const either = keys[0]?.includes(" ");
  return (
    <span className="flex items-center gap-1">
      {keys.map((key, i) => (
        <span key={key} className="flex items-center gap-1">
          {i > 0 && (
            <span className="text-caption text-muted-foreground">
              {either ? "or" : "then"}
            </span>
          )}
          <kbd className="rounded border border-border bg-muted px-1.5 font-mono text-caption">
            {key}
          </kbd>
        </span>
      ))}
    </span>
  );
}

function ShortcutsHelp({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const oneKey = useOneKeyShortcuts();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[35rem]">
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>
            {oneKey
              ? "Single-key shortcuts can be turned off in the account menu."
              : "Single-key shortcuts are off. Turn them on in the account menu; ⌘ K always works."}
          </DialogDescription>
        </DialogHeader>
        <div className="-mx-6 max-h-[60vh] space-y-5 overflow-y-auto px-6">
          {SHORTCUTS.map(({ group, keys }) => (
            <section key={group} className="space-y-2">
              <h3 className="text-label">{group}</h3>
              <dl className="divide-y divide-border">
                {keys.map(([combo, what]) => (
                  <div
                    key={what}
                    className="flex items-center justify-between gap-4 py-1.5"
                  >
                    <dt className="text-body">{what}</dt>
                    <dd>
                      <Keys keys={combo} />
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** The newest sessions, so one can be opened by its title. Read when the menu opens. */
function RecentSessions({
  orgId,
  go,
}: {
  orgId: string;
  go: (href: string) => void;
}) {
  const { sessions } = useApi(Q.sessions(orgId));
  if (sessions.length === 0) return null;
  return (
    <CommandGroup heading="Recent sessions">
      {sessions.slice(0, 8).map((s) => (
        <CommandItem
          key={s.id}
          value={`session ${s.id} ${titleOf(s)}`}
          onSelect={() => go(`/dashboard/${orgId}/sessions/${s.id}`)}
        >
          <PlayCircle aria-hidden="true" />
          <span className="truncate">{titleOf(s)}</span>
        </CommandItem>
      ))}
    </CommandGroup>
  );
}

/**
 * What the menu can do to the session on screen. Only these name people (the toast after an assignment), so only
 * they wait for the members, which the session's page has read already. The rest of the menu opens without them.
 */
function SessionCommands({
  orgId,
  sessionId,
  myId,
  onClose,
}: {
  orgId: string;
  sessionId: string;
  myId: string;
  onClose: () => void;
}) {
  const { members } = useApi(Q.members(orgId));
  async function triage(fields: TriagePatch) {
    onClose();
    const result = await changes.updateSession(orgId, sessionId, fields);
    if (result.ok) toast.success(triageDone(fields, members));
    else toast.error(result.error);
  }
  return (
    <CommandGroup heading="This session">
      {STATE_OPTIONS.map((option) => (
        <CommandItem
          key={option.value}
          value={`set state ${option.label}`}
          onSelect={() => void triage({ triage: option.value })}
        >
          <StateIcon state={option.value} />
          Set state to {option.label}
          <CommandShortcut>{option.hint}</CommandShortcut>
        </CommandItem>
      ))}
      {PRIORITIES.map((p) => (
        <CommandItem
          key={p}
          value={`set priority ${PRIORITY_LABEL[p]}`}
          onSelect={() => void triage({ priority: p })}
        >
          <PriorityIcon priority={p} />
          Set priority to {PRIORITY_LABEL[p]}
        </CommandItem>
      ))}
      <CommandItem
        value="assign to me"
        onSelect={() => void triage({ assigneeId: myId })}
      >
        <UserRound aria-hidden="true" />
        Assign to me
        <CommandShortcut>I</CommandShortcut>
      </CommandItem>
      <CommandItem
        value="unassign"
        onSelect={() => void triage({ assigneeId: null })}
      >
        <UserRound aria-hidden="true" />
        Unassign
      </CommandItem>
    </CommandGroup>
  );
}

function Palette({
  orgId,
  onClose,
  onHelp,
}: {
  orgId: string;
  onClose: () => void;
  onHelp: () => void;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { me, org } = useOrg(orgId);
  const projects = useProjects(orgId);
  const { views } = useApi(Q.views(orgId));
  const [search, setSearch] = useState("");
  const base = `/dashboard/${orgId}`;
  // On a session's page the menu can triage it.
  const sessionId = pathname.match(
    new RegExp(`^${base}/sessions/([^/]+)$`),
  )?.[1];

  const go = (href: string) => {
    onClose();
    router.push(href);
  };

  return (
    <Command label="Command menu" loop>
      <CommandInput
        placeholder="Type a command or search…"
        value={search}
        onValueChange={setSearch}
      />
      <CommandList>
        {sessionId && atLeast(org.role, "member") && (
          <Suspense fallback={null}>
            <SessionCommands
              orgId={orgId}
              sessionId={sessionId}
              myId={me.user.id}
              onClose={onClose}
            />
          </Suspense>
        )}
        <CommandGroup heading="Triage">
          {INBOX.map(({ label, filter, count }) => (
            <CommandItem
              key={label}
              value={`triage ${label}`}
              onSelect={() => go(filterHref(orgId, filter))}
            >
              {count === "new" ? (
                <Inbox aria-hidden="true" />
              ) : (
                <UserRound aria-hidden="true" />
              )}
              {label}
            </CommandItem>
          ))}
          <CommandItem
            value="triage urgent open"
            onSelect={() =>
              go(filterHref(orgId, { priority: "urgent", triage: "open" }))
            }
          >
            <PriorityIcon priority="urgent" />
            Urgent and open
          </CommandItem>
          {views.map((view) => (
            <CommandItem
              key={view.id}
              value={`view ${view.name} ${view.id}`}
              onSelect={() => go(filterHref(orgId, view.filter))}
            >
              {view.shared ? (
                <Users aria-hidden="true" />
              ) : (
                <Bookmark aria-hidden="true" />
              )}
              <span className="truncate">{view.name}</span>
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandGroup heading="Go to">
          {Object.entries(GO).map(([key, { label, path }]) => (
            <CommandItem
              key={key}
              value={`go to ${label}`}
              onSelect={() => go(`${base}${path}`)}
            >
              {
                {
                  s: <PlayCircle aria-hidden="true" />,
                  p: <FolderKanban aria-hidden="true" />,
                  m: <Users aria-hidden="true" />,
                  t: <Settings aria-hidden="true" />,
                }[key]
              }
              {label}
              <CommandShortcut>G {key.toUpperCase()}</CommandShortcut>
            </CommandItem>
          ))}
          <CommandItem
            value="go to integrations connections"
            onSelect={() => go(`${base}/settings/integrations`)}
          >
            <Plug aria-hidden="true" />
            Integrations
          </CommandItem>
          <CommandItem
            value="go to api tokens"
            onSelect={() => go(`${base}/settings/tokens`)}
          >
            <KeyRound aria-hidden="true" />
            API tokens
          </CommandItem>
          {projects.map((project) => (
            <CommandItem
              key={project.id}
              value={`project ${project.name} ${project.id}`}
              onSelect={() => go(`${base}/projects/${project.id}`)}
            >
              <FolderKanban aria-hidden="true" />
              <span className="truncate">{project.name}</span>
            </CommandItem>
          ))}
        </CommandGroup>
        <Suspense fallback={null}>
          <RecentSessions orgId={orgId} go={go} />
        </Suspense>
        {search.trim() && (
          <CommandGroup heading="Search" forceMount>
            <CommandItem
              // Shown whatever is typed, after every real match: Enter searches only when nothing else fits.
              forceMount
              value="search sessions"
              onSelect={() =>
                go(filterHref(orgId, { q: search.trim().slice(0, 100) }))
              }
            >
              <Search aria-hidden="true" />
              <span className="truncate">
                Search sessions for “{search.trim()}”
              </span>
            </CommandItem>
          </CommandGroup>
        )}
        <CommandGroup heading="Help">
          <CommandItem
            value="keyboard shortcuts help"
            onSelect={() => {
              onClose();
              onHelp();
            }}
          >
            <Keyboard aria-hidden="true" />
            Keyboard shortcuts
            <CommandShortcut>?</CommandShortcut>
          </CommandItem>
          <CommandItem value="docs documentation" onSelect={() => go("/docs")}>
            <BookOpen aria-hidden="true" />
            Docs
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </Command>
  );
}

/**
 * The command menu (⌘ K or Ctrl K, or the button in the top bar), the shortcut sheet (`?`) and the `g` sequences.
 * It lives in the top bar, so it is on every page of an organisation.
 */
export function CommandCenter({ orgId }: { orgId: string }) {
  const router = useRouter();
  const oneKey = useOneKeyShortcuts();
  const [open, setOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const armed = useRef(0);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (
        event.key.toLowerCase() === "k" &&
        (event.metaKey || event.ctrlKey) &&
        !event.altKey
      ) {
        event.preventDefault();
        setHelp(false);
        setOpen((was) => !was);
        return;
      }
      if (!oneKey || !plainKey(event)) return;
      const target = GO[event.key];
      if (target && Date.now() - armed.current < SEQUENCE_MS) {
        // Handled before the page's own single keys (s, p on a session), which see `defaultPrevented`.
        armed.current = 0;
        event.preventDefault();
        router.push(`/dashboard/${orgId}${target.path}`);
      } else if (event.key === "g") {
        armed.current = Date.now();
      } else if (event.key === "?") {
        event.preventDefault();
        setHelp(true);
      } else {
        armed.current = 0;
      }
    }
    // The capture phase runs first, so a `g` sequence wins over a page's own single-key shortcut.
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [oneKey, orgId, router]);

  return (
    <>
      <button
        type="button"
        aria-label="Open command menu"
        aria-keyshortcuts="Meta+K Control+K"
        onClick={() => setOpen(true)}
        className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        <CommandIcon aria-hidden="true" className="size-[18px]" />
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent
          showCloseButton={false}
          className="top-[15vh] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-[36rem]"
        >
          <DialogTitle className="sr-only">Command menu</DialogTitle>
          <DialogDescription className="sr-only">
            Type to find a page, a view, a session or an action. Arrow keys
            move, Enter runs it, Esc closes.
          </DialogDescription>
          {open && (
            <Palette
              orgId={orgId}
              onClose={() => setOpen(false)}
              onHelp={() => setHelp(true)}
            />
          )}
        </DialogContent>
      </Dialog>
      <ShortcutsHelp open={help} onOpenChange={setHelp} />
    </>
  );
}
