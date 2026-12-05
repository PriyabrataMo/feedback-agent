"use client";

import { Suspense } from "react";
import Link from "next/link";
import { Download, Gauge, Info } from "lucide-react";
import { cn } from "@/lib/cn";
import {
  EmptyState,
  ListSkeleton,
  Lozenge,
  PageHeader,
  Section,
} from "@/components/app/bits";
import { selectClass } from "@/components/app/confirm";
import { useSessionParams } from "@/components/app/sessions";
import { useHydrated } from "@/components/app/until-hydrated";
import { UsageTrend } from "@/components/usage/usage-trend";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { atLeast } from "@/lib/platform";
import { useApi, useApiIfAny, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import {
  FEATURE_LABEL,
  bannerText,
  formatBytes,
  formatCount,
  formatMinutes,
  isPeriod,
  limitText,
  meter,
  periodLabel,
  periodRange,
  recentPeriods,
  usageCsv,
  type Usage,
  type UsageLevel,
} from "@/lib/usage";

const FILL: Record<UsageLevel, string> = {
  ok: "bg-primary",
  warning: "bg-meter-warning",
  reached: "bg-destructive",
};

/** One figure against its plan figure: a bar that turns amber at 80% and red at 100%, or the figure alone. */
function Meter({
  label,
  used,
  allowed,
  display,
  limit,
  hint,
  neutral = false,
}: {
  label: string;
  used: number;
  allowed: number | null;
  /** How `used` reads, e.g. "12 min". */
  display?: string;
  /** How `allowed` reads. */
  limit?: string;
  hint?: string;
  /** A setting shown against its maximum (retention): no amber or red, since reaching it is a choice. */
  neutral?: boolean;
}) {
  const m = meter(label, used, allowed);
  const level = neutral ? "ok" : m.level;
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-md border border-border p-4">
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm text-muted-foreground">{label}</h3>
        {level === "warning" && <Lozenge tone="yellow">80%+</Lozenge>}
        {level === "reached" && <Lozenge tone="red">Reached</Lozenge>}
      </div>
      <p className="text-title font-semibold tabular-nums">
        {display ?? formatCount(used)}
        {allowed !== null && (
          <span className="text-body font-normal text-muted-foreground">
            {" "}
            of {limit ?? formatCount(allowed)}
          </span>
        )}
      </p>
      {allowed !== null && (
        <div
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={allowed}
          aria-valuenow={Math.min(used, allowed)}
          aria-valuetext={
            neutral
              ? `${label}: ${display ?? formatCount(used)} of ${limit ?? formatCount(allowed)}`
              : m.label
          }
          className="h-2 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn("h-full rounded-full", FILL[level])}
            style={{ width: `${m.fill}%` }}
          />
        </div>
      )}
      {hint && <p className="text-sm text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** The banner's words, shown on the dashboard and atop this page to owners and admins. Informational only. */
export function UsageNotice({
  usage,
  orgId,
}: {
  usage: Usage;
  orgId?: string;
}) {
  const text = bannerText(usage);
  if (!text) return null;
  const reached = usage.level === "reached";
  return (
    <div
      role="status"
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-1 rounded-card border px-4 py-3 text-body",
        reached
          ? "border-destructive/40 bg-lz-red text-lz-red-fg"
          : "border-meter-warning/40 bg-lz-yellow text-lz-yellow-fg",
      )}
    >
      <Info aria-hidden="true" className="size-4 shrink-0" />
      <span className="min-w-0 flex-1">{text}</span>
      {orgId && (
        <Link
          href={`/dashboard/${orgId}/settings/usage`}
          className="font-semibold underline underline-offset-2"
        >
          See usage
        </Link>
      )}
    </div>
  );
}

/** The dashboard's banner: read without suspending, so the page never waits for it, and only for admins. */
export function UsageBanner({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  return atLeast(org.role, "admin") ? <AdminBanner orgId={orgId} /> : null;
}

function AdminBanner({ orgId }: { orgId: string }) {
  const usage = useApiIfAny(Q.usage(orgId));
  return usage ? <UsageNotice usage={usage} orgId={orgId} /> : null;
}

function download(usage: Usage) {
  const url = URL.createObjectURL(
    new Blob([usageCsv(usage)], { type: "text/csv;charset=utf-8" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = `showbug-usage-${usage.period}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

function Plan({ usage }: { usage: Usage }) {
  const { plan } = usage;
  const changed = (key: string) =>
    plan.overridden.includes(key) ? " (set for you)" : "";
  const retention = plan.retentionDaysChoices.length
    ? `Up to ${Math.max(...plan.retentionDaysChoices)} days`
    : "—";
  const rows: [string, string][] = [
    [
      "Reports a month",
      limitText(plan.reportsPerPeriod) + changed("reports_per_period"),
    ],
    [
      "Longest report",
      (plan.maxReportSeconds === null
        ? "Unlimited"
        : `${Math.round(plan.maxReportSeconds / 60)} min`) +
        changed("max_report_seconds"),
    ],
    ["Projects", limitText(plan.projects) + changed("projects")],
    ["Seats", limitText(plan.seats) + changed("seats")],
    ["Retention", retention + changed("retention_days_choices")],
  ];
  return (
    <Section
      title={
        <span className="flex flex-wrap items-center gap-2">
          {plan.name} plan
          {plan.overridden.length > 0 && (
            <Lozenge tone="blue">Adjusted</Lozenge>
          )}
        </span>
      }
      description={`${periodLabel(usage.period)}: ${periodRange(usage.periodStart, usage.periodEnd)}, in UTC. Counts reset on the 1st of each month.`}
    >
      <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="font-semibold">{value}</dd>
          </div>
        ))}
        <div className="min-w-0 sm:col-span-2 lg:col-span-3">
          <dt className="text-sm text-muted-foreground">Included</dt>
          <dd className="mt-1 flex flex-wrap gap-1.5">
            {plan.features.map((f) => (
              <Lozenge key={f}>{FEATURE_LABEL[f] ?? f}</Lozenge>
            ))}
          </dd>
        </div>
      </dl>
    </Section>
  );
}

function Meters({ usage }: { usage: Usage }) {
  const m = usage.meters;
  const perReport = usage.plan.maxReportSeconds;
  return (
    <Section
      title="This period"
      description="A report counts when a session ends with something said and its voice call connected. Nothing stops working when a figure passes the plan's."
    >
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Meter
          label="Reports"
          used={m.reports.used}
          allowed={m.reports.included}
          hint={`${formatCount(m.sessions)} sessions started`}
        />
        <Meter
          label="Voice minutes"
          used={m.voiceSeconds}
          allowed={null}
          display={formatMinutes(m.voiceSeconds)}
          hint={`${formatCount(m.voiceCalls)} calls${
            perReport ? `, up to ${Math.round(perReport / 60)} min each` : ""
          }`}
        />
        <Meter
          label="Storage"
          used={m.storageBytes}
          allowed={null}
          display={formatBytes(m.storageBytes)}
          hint="Recordings and replays from this period"
        />
        <Meter
          label="Deliveries"
          used={m.deliveries}
          allowed={null}
          hint="Tickets and messages sent to your tools"
        />
        <Meter
          label="Projects"
          used={m.projects.used}
          allowed={m.projects.allowed}
        />
        <Meter
          label="Seats"
          used={m.seats.used}
          allowed={m.seats.allowed}
          hint={m.seats.allowed === null ? "Unlimited on this plan" : undefined}
        />
        <Meter
          label="Retention"
          used={m.retention.days}
          allowed={m.retention.max}
          display={`${m.retention.days} days`}
          limit={
            m.retention.max === null ? undefined : `${m.retention.max} days`
          }
          hint="How long sessions are kept"
          neutral
        />
      </div>
    </Section>
  );
}

function ByProject({ usage }: { usage: Usage }) {
  const rows = usage.byProject;
  return (
    <Section
      flush
      title="By project"
      description={`What each project used in ${periodLabel(usage.period)}.`}
    >
      <Table label="Usage by project">
        <TableHeader>
          <TableRow>
            <TableHead className="pl-5">Project</TableHead>
            <TableHead className="text-right">Reports</TableHead>
            <TableHead className="text-right">Sessions</TableHead>
            <TableHead className="text-right">Voice</TableHead>
            <TableHead className="text-right">Storage</TableHead>
            <TableHead className="pr-5 text-right">Deliveries</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.length === 0 ? (
            <TableRow>
              <TableCell colSpan={6} className="pl-5 text-muted-foreground">
                No projects yet.
              </TableCell>
            </TableRow>
          ) : (
            rows.map((p) => (
              <TableRow key={p.projectId} className="h-[35px]">
                <TableCell
                  className="max-w-64 truncate pl-5"
                  title={p.name ?? p.projectId}
                >
                  {p.name ?? (
                    <span className="text-muted-foreground">
                      Deleted project
                    </span>
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatCount(p.reports)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatCount(p.sessions)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatMinutes(p.voiceSeconds)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatBytes(p.storageBytes)}
                </TableCell>
                <TableCell className="pr-5 text-right tabular-nums">
                  {formatCount(p.deliveries)}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </Section>
  );
}

function Figures({ orgId, period }: { orgId: string; period?: string }) {
  const usage = useApi(Q.usage(orgId, period));
  return (
    <>
      <UsageNotice usage={usage} />
      <Plan usage={usage} />
      <Meters usage={usage} />
      <Section
        title="Last six months"
        description="Reports each month, against the reports your plan includes."
      >
        <UsageTrend
          trend={usage.trend}
          included={usage.plan.reportsPerPeriod}
        />
      </Section>
      <ByProject usage={usage} />
      <div className="flex justify-end">
        <Button variant="outline" onClick={() => download(usage)}>
          <Download aria-hidden="true" />
          Export CSV
        </Button>
      </div>
    </>
  );
}

/** The month this browser is in, in UTC: the newest choice of the picker. */
const thisPeriod = () => new Date().toISOString().slice(0, 7);

function Body({ orgId }: { orgId: string }) {
  const nav = useSessionParams();
  const ready = useHydrated();
  const asked = nav.params.get("period");
  const period = isPeriod(asked) ? asked : undefined;
  const choices = recentPeriods(thisPeriod(), 12);
  return (
    <>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="usage-period" className="text-sm font-semibold">
            Month
          </label>
          <select
            id="usage-period"
            className={`${selectClass} min-w-44`}
            value={period && period !== choices[0] ? period : ""}
            disabled={!ready}
            onChange={(event) => nav.set("period", event.target.value)}
          >
            {choices.map((p, i) => (
              <option key={p} value={i === 0 ? "" : p}>
                {periodLabel(p)}
                {i === 0 ? " (this month)" : ""}
              </option>
            ))}
          </select>
        </div>
        {nav.pending && (
          <p className="pb-2 text-sm text-muted-foreground">Updating…</p>
        )}
      </div>
      <Suspense fallback={<ListSkeleton rows={6} />}>
        <Figures orgId={orgId} period={period} />
      </Suspense>
    </>
  );
}

export function UsageView({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  return (
    <>
      <PageHeader
        title="Usage"
        description="Your plan and how much of it this organisation has used, month by month."
      />
      {atLeast(org.role, "admin") ? (
        <Suspense fallback={<ListSkeleton rows={6} />}>
          <Body orgId={orgId} />
        </Suspense>
      ) : (
        <EmptyState
          icon={<Gauge />}
          title="Only owners and admins see usage"
          body="Ask an owner of this organisation about its plan."
        />
      )}
    </>
  );
}
