import { cn } from "@/lib/cn";
import { LinkButton } from "@/components/app/link-button";
import { messageFor } from "@/lib/platform";

/** Small presentational pieces shared by the dashboard pages. */
export function PageHeader({
  title,
  description,
  children,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0 space-y-1.5">
        <h1
          className={cn(
            "text-display font-semibold tracking-tight",
            // One line: a long name is cut, and the whole of it is in the tooltip.
            typeof title === "string" && "truncate",
          )}
          title={typeof title === "string" ? title : undefined}
        >
          {title}
        </h1>
        {description && (
          <p className="max-w-3xl text-base text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {children && (
        <div className="flex flex-wrap items-center gap-2">{children}</div>
      )}
    </div>
  );
}

export function Section({
  title,
  description,
  action,
  children,
  className,
  flush = false,
  id,
}: {
  /** An anchor, so a link can open the page at this section. */
  id?: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  /** Let a table run edge to edge instead of padding the body. */
  flush?: boolean;
}) {
  return (
    <section
      id={id}
      className={cn(
        "scroll-mt-20 rounded-card border border-border bg-card text-card-foreground",
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-4">
        <div className="min-w-0 space-y-1">
          <h2 className="text-title font-semibold">{title}</h2>
          {description && (
            <p className="max-w-3xl text-body text-muted-foreground">
              {description}
            </p>
          )}
        </div>
        {action}
      </div>
      <div className={flush ? undefined : "p-5"}>{children}</div>
    </section>
  );
}

export function EmptyState({
  title,
  body,
  icon,
  children,
}: {
  title: string;
  body: React.ReactNode;
  icon?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-card border border-dashed border-input/50 bg-card px-6 py-14 text-center">
      {icon && (
        <span
          aria-hidden="true"
          className="grid size-12 place-items-center rounded-full bg-accent text-accent-foreground [&_svg]:size-6"
        >
          {icon}
        </span>
      )}
      <h2 className="text-title font-semibold">{title}</h2>
      <p className="max-w-md text-body-lg text-muted-foreground">{body}</p>
      {children && <div className="mt-2">{children}</div>}
    </div>
  );
}

/** A page about one thing that is not there, or not the reader's to see (as the org's error.tsx says for a 404). */
export function NotFoundState() {
  return (
    <EmptyState title="Not found" body={messageFor("not_found")}>
      <LinkButton href="/dashboard">Back to the dashboard</LinkButton>
    </EmptyState>
  );
}

export type Tone = "neutral" | "blue" | "green" | "red" | "yellow";

const TONES: Record<Tone, string> = {
  neutral: "bg-lz-neutral text-lz-neutral-fg",
  blue: "bg-lz-blue text-lz-blue-fg",
  green: "bg-lz-green text-lz-green-fg",
  red: "bg-lz-red text-lz-red-fg",
  yellow: "bg-lz-yellow text-lz-yellow-fg",
};

/** A Jira-style status lozenge. */
export function Lozenge({
  tone = "neutral",
  children,
}: {
  tone?: Tone;
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-5 max-w-full items-center rounded-[4px] px-1.5 text-caption font-semibold whitespace-nowrap",
        TONES[tone],
      )}
    >
      {children}
    </span>
  );
}

export function StatusDot({ status }: { status: string }) {
  if (status === "active") return <Lozenge tone="green">Active</Lozenge>;
  return (
    <Lozenge tone="yellow">
      {status === "suspended" ? "Paused" : status}
    </Lozenge>
  );
}

// "Ended" is a fact, not good news: neutral. Only a live recording is blue.
const SESSION: Record<string, [Tone, string]> = {
  active: ["blue", "Recording"],
  ended: ["neutral", "Ended"],
  abandoned: ["neutral", "Abandoned"],
};

export function SessionStatus({ status }: { status: string }) {
  const [tone, label] = SESSION[status] ?? ["neutral", status];
  return <Lozenge tone={tone}>{label}</Lozenge>;
}

const DOT: Record<string, string> = {
  active: "bg-lz-blue-fg motion-safe:animate-pulse",
  ended: "bg-muted-foreground/70",
  abandoned: "border border-muted-foreground/70",
};

/** The status in a list: a small dot and the word, quieter than a filled lozenge. */
export function SessionStatusDot({
  status,
  compact,
}: {
  status: string;
  /** Classes for the word, to keep it for screen readers only where the list is narrow. */
  compact?: string;
}) {
  const [, label] = SESSION[status] ?? ["neutral", status];
  return (
    <span
      className="inline-flex items-center gap-2 whitespace-nowrap"
      title={label}
    >
      <span
        aria-hidden="true"
        className={cn("size-2 shrink-0 rounded-full", DOT[status])}
      />
      <span className={compact}>{label}</span>
    </span>
  );
}

const TICKET: Record<string, [Tone, string]> = {
  created: ["green", "Created"],
  failed: ["red", "Failed"],
  skipped: ["neutral", "No tracker"],
};

export function TicketStatus({
  status,
}: {
  status: string | null | undefined;
}) {
  if (!status) return <Lozenge tone="yellow">Pending</Lozenge>;
  const [tone, label] = TICKET[status] ?? ["neutral", status];
  return <Lozenge tone={tone}>{label}</Lozenge>;
}

/** "1m 05s" from two timestamps, or null while the session is still open. */
export function duration(start: string, end: string | null | undefined) {
  if (!end) return null;
  const s = Math.max(
    0,
    Math.round((Date.parse(end) - Date.parse(start)) / 1000),
  );
  if (Number.isNaN(s)) return null;
  return s < 60
    ? `${s}s`
    : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

export function PageSkeleton() {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Loading">
      <div className="h-8 w-56 animate-pulse rounded-md bg-muted" />
      <div className="h-5 w-96 max-w-full animate-pulse rounded-md bg-muted" />
      <div className="h-64 animate-pulse rounded-lg bg-muted" />
    </div>
  );
}

const bar = "animate-pulse rounded-md bg-muted";

/** The sessions list while it loads: title, the three filters and a table. */
export function SessionsSkeleton() {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Loading">
      <div className={`h-8 w-40 ${bar}`} />
      <div className={`h-5 w-96 max-w-full ${bar}`} />
      <div className="flex gap-3">
        <div className={`h-14 w-44 ${bar}`} />
        <div className={`h-14 w-44 ${bar}`} />
        <div className={`h-14 w-44 ${bar}`} />
      </div>
      <ListSkeleton rows={6} />
    </div>
  );
}

/** One session while it loads: title, ticket and details beside the replay. */
export function SessionSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading">
      <div className={`h-8 w-72 ${bar}`} />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,4fr)]">
        <div className={`h-[28rem] rounded-card ${bar}`} />
        <div className={`h-[28rem] rounded-card ${bar}`} />
      </div>
    </div>
  );
}

/** The placeholder for a table or list that loads inside an already-visible page. */
export function ListSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div className="space-y-2" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-11 animate-pulse rounded-md bg-muted" />
      ))}
    </div>
  );
}

export function FormError({
  id,
  message,
}: {
  id?: string;
  message?: string | null;
}) {
  if (!message) return null;
  return (
    <p id={id} role="alert" className="text-sm font-medium text-destructive">
      {message}
    </p>
  );
}
