"use client";

import {
  Check,
  Circle,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleSlash,
  Minus,
  OctagonAlert,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { Menu as MenuPrimitive } from "@base-ui/react/menu";
import { cn } from "@/lib/cn";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Member, TriagePatch } from "@/lib/platform";
import {
  PRIORITIES,
  PRIORITY_LABEL,
  TRIAGE_LABEL,
  TRIAGE_STATES,
  type Priority,
  type Triage,
} from "@/lib/triage";

const STATE_ICON: Record<Triage, [LucideIcon, string]> = {
  new: [CircleDashed, "text-lz-blue-fg"],
  triaged: [Circle, "text-muted-foreground"],
  in_progress: [CircleDot, "text-lz-yellow-fg"],
  resolved: [CircleCheck, "text-lz-green-fg"],
  ignored: [CircleSlash, "text-muted-foreground"],
};

/**
 * Three bars, as many filled as the priority is high and the rest faint, so Low reads as one bar of three. Lucide's
 * signal icons draw only the filled bars, and its Low was two specks.
 */
function Bars({ level, className }: { level: 1 | 2 | 3; className: string }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className={className}>
      {[
        [2, 9, 6],
        [6.5, 6, 9],
        [11, 3, 12],
      ].map(([x, y, h], i) => (
        <rect
          key={x}
          x={x}
          y={y}
          width={3}
          height={h}
          rx={1}
          fill="currentColor"
          opacity={i < level ? 1 : 0.25}
        />
      ))}
    </svg>
  );
}

const PRIORITY_ICON: Record<
  Priority | "none",
  (props: { className: string }) => React.ReactNode
> = {
  urgent: (props) => <OctagonAlert aria-hidden="true" {...props} />,
  high: (props) => <Bars level={3} {...props} />,
  medium: (props) => <Bars level={2} {...props} />,
  low: (props) => <Bars level={1} {...props} />,
  none: (props) => <Minus aria-hidden="true" {...props} />,
};
const PRIORITY_TONE: Record<Priority | "none", string> = {
  urgent: "text-lz-red-fg",
  high: "text-foreground",
  medium: "text-foreground",
  low: "text-foreground",
  none: "text-muted-foreground",
};

export function StateIcon({ state }: { state: Triage }) {
  const [Icon, tone] = STATE_ICON[state];
  return <Icon aria-hidden="true" className={cn("size-4 shrink-0", tone)} />;
}

export function PriorityIcon({ priority }: { priority: Priority | null }) {
  const key = priority ?? "none";
  return PRIORITY_ICON[key]({
    className: cn("size-4 shrink-0", PRIORITY_TONE[key]),
  });
}

/** The state in a list: its icon and its word. `compact` keeps the word for screen readers and the tooltip only. */
export function TriageState({
  state,
  compact,
}: {
  state: Triage;
  compact?: boolean;
}) {
  return (
    <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap"
      title={TRIAGE_LABEL[state]}
    >
      <StateIcon state={state} />
      <span className={cn(compact && "sr-only")}>{TRIAGE_LABEL[state]}</span>
    </span>
  );
}

export const priorityLabel = (p: Priority | null) =>
  p ? PRIORITY_LABEL[p] : "No priority";

export function PriorityLabel({
  priority,
  compact,
}: {
  priority: Priority | null;
  compact?: string;
}) {
  return (
    <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap"
      title={priorityLabel(priority)}
    >
      <PriorityIcon priority={priority} />
      <span className={compact}>{priorityLabel(priority)}</span>
    </span>
  );
}

const initials = (value: string) =>
  value
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("") || "?";

export const memberName = (m: Pick<Member, "name" | "email">) =>
  m.name || m.email;

/** Who has a session: a member by name, "Former member" for someone who left, or nobody. */
export function assigneeName(
  members: readonly Member[],
  id: string | null | undefined,
): string {
  if (!id) return "Unassigned";
  const member = members.find((m) => m.userId === id);
  return member ? memberName(member) : "Former member";
}

export function AssigneeAvatar({ name }: { name: string | null }) {
  return name ? (
    // Drawn by CSS, not as text: a control labelled "Assignee: Ann Lee" must not also read "AL" (WCAG 2.5.3).
    <span
      aria-hidden="true"
      data-initials={initials(name)}
      className="grid size-5 shrink-0 place-items-center rounded-full bg-lz-blue text-[0.625rem] font-bold text-lz-blue-fg before:content-[attr(data-initials)]"
    />
  ) : (
    <UserRound
      aria-hidden="true"
      className="size-4 shrink-0 text-muted-foreground"
    />
  );
}

export function Assignee({
  members,
  id,
  compact,
}: {
  members: readonly Member[];
  id: string | null | undefined;
  compact?: string;
}) {
  const name = assigneeName(members, id);
  return (
    <span
      className="inline-flex max-w-full min-w-0 items-center gap-1.5"
      title={name}
    >
      <AssigneeAvatar name={id ? name : null} />
      <span className={cn("truncate", !id && "text-muted-foreground", compact)}>
        {name}
      </span>
    </span>
  );
}

type Option<T> = {
  value: T;
  label: string;
  icon: React.ReactNode;
  /** The key that picks it while the menu is open, shown next to it. */
  hint?: string;
};

export const STATE_OPTIONS: Option<Triage>[] = TRIAGE_STATES.map((s, i) => ({
  value: s,
  label: TRIAGE_LABEL[s],
  icon: <StateIcon state={s} />,
  hint: String(i + 1),
}));

export const PRIORITY_OPTIONS: Option<Priority | null>[] = [
  ...PRIORITIES.map((p) => ({
    value: p,
    label: PRIORITY_LABEL[p],
    icon: <PriorityIcon priority={p} />,
  })),
  { value: null, label: "No priority", icon: <PriorityIcon priority={null} /> },
];

/** Everyone who can be given a session, the caller first; "Unassigned" last. */
export function assigneeOptions(
  members: readonly Member[],
  me: string,
): Option<string | null>[] {
  const sorted = [...members].sort(
    (a, b) =>
      Number(b.userId === me) - Number(a.userId === me) ||
      memberName(a).localeCompare(memberName(b)),
  );
  return [
    ...sorted.map((m) => ({
      value: m.userId,
      label: m.userId === me ? `${memberName(m)} (you)` : memberName(m),
      icon: <AssigneeAvatar name={memberName(m)} />,
    })),
    { value: null, label: "Unassigned", icon: <AssigneeAvatar name={null} /> },
  ];
}

const key = (value: string | null) => value ?? "none";

/**
 * A menu of the values one triage field can take, the current one ticked. The trigger is the caller's (a button in
 * the triage bar, the bulk bar or a row), so the same choices look right everywhere.
 */
export function Picker<T extends string | null>({
  label,
  options,
  current,
  onPick,
  trigger,
  children,
  open,
  onOpenChange,
}: {
  label: string;
  options: Option<T>[];
  current?: T;
  onPick: (value: T) => void;
  trigger: React.ReactElement;
  children: React.ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger render={trigger}>{children}</DropdownMenuTrigger>
      <DropdownMenuContent className="w-auto min-w-52">
        {/* Radio items, so a screen reader hears which one is current (aria-checked). */}
        <MenuPrimitive.RadioGroup
          value={current === undefined ? "" : key(current)}
        >
          <DropdownMenuLabel>{label}</DropdownMenuLabel>
          {options.map((option) => (
            <MenuPrimitive.RadioItem
              key={key(option.value)}
              value={key(option.value)}
              closeOnClick
              onClick={() => onPick(option.value)}
              className="relative flex cursor-default items-center gap-1.5 rounded-sm px-2 py-1.5 text-sm outline-hidden select-none focus:bg-accent focus:text-accent-foreground max-sm:min-h-11 [&_svg]:pointer-events-none [&_svg]:shrink-0"
            >
              {option.icon}
              <span className="min-w-0 flex-1 truncate">{option.label}</span>
              <MenuPrimitive.RadioItemIndicator>
                <Check aria-hidden="true" className="size-4 text-foreground" />
              </MenuPrimitive.RadioItemIndicator>
              {option.hint && (
                <kbd
                  aria-hidden="true"
                  className="ml-2 text-caption text-muted-foreground"
                >
                  {option.hint}
                </kbd>
              )}
            </MenuPrimitive.RadioItem>
          ))}
        </MenuPrimitive.RadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** What a toast says once a triage change is saved. */
export function triageDone(
  fields: TriagePatch,
  members: Parameters<typeof assigneeName>[0],
  count?: number,
): string {
  const what =
    count === undefined
      ? ""
      : ` for ${count} ${count === 1 ? "session" : "sessions"}`;
  if (fields.triage)
    return `State set to ${TRIAGE_LABEL[fields.triage]}${what}`;
  if (fields.priority !== undefined)
    return `Priority set to ${priorityLabel(fields.priority)}${what}`;
  return fields.assigneeId
    ? `Assigned to ${assigneeName(members, fields.assigneeId)}${what}`
    : `Unassigned${what}`;
}
