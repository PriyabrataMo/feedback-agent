"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { BarChart3 } from "lucide-react";
import {
  EmptyState,
  ListSkeleton,
  Lozenge,
  PageHeader,
  Section,
} from "@/components/app/bits";
import { selectClass } from "@/components/app/confirm";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { useSessionParams } from "@/components/app/sessions";
import { useHydrated } from "@/components/app/until-hydrated";
import { SeverityChart } from "@/components/insights/severity-chart";
import { KIND_LABEL } from "@/components/integrations/types";
import {
  FACETS,
  FACET_LABEL,
  INSIGHT_RANGES,
  parseRange,
  type Facet,
  type OrgStats,
} from "@/lib/insights";
import { useApi, useProjects } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";
import { cn } from "@/lib/cn";

const number = (n: number) => n.toLocaleString("en-US");

/** `/dashboard/<org>/sessions?browser=Chrome&project=…`: the sessions behind one value of a breakdown. */
function sessionsHref(
  orgId: string,
  facets: Partial<Record<Facet, string>>,
  project?: string,
) {
  const params = new URLSearchParams(facets as Record<string, string>);
  if (project) params.set("project", project);
  return `/dashboard/${orgId}/sessions?${params}`;
}

function Stat({
  label,
  value,
  hint,
  href,
}: {
  label: string;
  value: number;
  hint: string;
  href?: string;
}) {
  const body = (
    <>
      <span className="text-sm font-semibold text-muted-foreground">
        {label}
      </span>
      <span className="text-display font-semibold tabular-nums">
        {number(value)}
      </span>
      <span className="text-sm text-muted-foreground">{hint}</span>
    </>
  );
  const box =
    "flex flex-col gap-1 rounded-card border border-border bg-card p-4 text-card-foreground";
  return href ? (
    <PrefetchLink
      href={href}
      className={cn(
        box,
        "outline-none hover:border-primary/60 focus-visible:ring-2 focus-visible:ring-ring",
      )}
    >
      {body}
    </PrefetchLink>
  ) : (
    <div className={box}>{body}</div>
  );
}

/** A ranked list with each count as a thin bar, so the eye compares lengths, not digits. */
function Ranked({
  rows,
  empty,
  label,
}: {
  rows: { key: string; text: string; count: number; href?: string }[];
  empty: string;
  label: string;
}) {
  if (rows.length === 0)
    return <p className="text-body text-muted-foreground">{empty}</p>;
  const most = Math.max(...rows.map((r) => r.count), 1);
  return (
    <ol className="space-y-2" aria-label={label}>
      {rows.map((row) => (
        <li key={row.key} className="space-y-1">
          <div className="flex items-baseline justify-between gap-3 text-body">
            {row.href ? (
              <PrefetchLink
                href={row.href}
                className="min-w-0 truncate font-medium text-primary underline-offset-2 hover:underline"
                title={row.text}
              >
                {row.text}
              </PrefetchLink>
            ) : (
              <span
                className="min-w-0 truncate font-mono text-sm"
                title={row.text}
              >
                {row.text}
              </span>
            )}
            <span className="shrink-0 tabular-nums text-muted-foreground">
              {number(row.count)}
            </span>
          </div>
          <div aria-hidden="true" className="h-1.5 rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-[var(--sev-high)]"
              style={{ width: `${Math.max(2, (row.count / most) * 100)}%` }}
            />
          </div>
        </li>
      ))}
    </ol>
  );
}

function DeliveryHealth({
  orgId,
  delivery,
}: {
  orgId: string;
  delivery: NonNullable<OrgStats["delivery"]>;
}) {
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-3 gap-3 text-center">
        {(
          [
            ["Delivered", delivery.succeeded],
            ["Gave up", delivery.failed],
            ["On their way", delivery.pending],
          ] as const
        ).map(([label, value]) => (
          <div key={label} className="rounded-md bg-muted px-2 py-3">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="text-title font-semibold tabular-nums">
              {number(value)}
            </dd>
          </div>
        ))}
      </dl>
      {delivery.problems.length === 0 ? (
        <p className="text-body text-muted-foreground">
          {delivery.succeeded + delivery.failed + delivery.pending === 0
            ? "Nothing was sent to an integration in this period."
            : "Every integration is delivering."}
        </p>
      ) : (
        <ul className="space-y-2">
          {delivery.problems.map((p) => (
            <li
              key={p.destinationId}
              className="flex flex-wrap items-center gap-2 text-body"
            >
              <Lozenge tone={p.status === "paused" ? "neutral" : "red"}>
                {p.status === "paused"
                  ? "Paused"
                  : p.status === "error"
                    ? "Needs attention"
                    : "Failing"}
              </Lozenge>
              <Link
                href={`/dashboard/${orgId}/projects/${seg(p.projectId)}/integrations`}
                className="max-w-full min-w-0 truncate font-medium text-primary underline-offset-2 hover:underline"
              >
                {KIND_LABEL[p.kind]} · {p.projectName ?? "Project"}
              </Link>
              {p.lastError && (
                <span
                  className="min-w-0 truncate text-sm text-muted-foreground"
                  title={p.lastError}
                >
                  {p.lastError}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Figures({
  orgId,
  days,
  project,
}: {
  orgId: string;
  days: string;
  project?: string;
}) {
  const stats = useApi(Q.stats(orgId, days, project));
  const { facets, total } = useApi(Q.facets(orgId, days, project));
  const base = `/dashboard/${orgId}/sessions`;
  const sessions = (facet: Partial<Record<Facet, string>>) =>
    sessionsHref(orgId, facet, project);

  if (stats.totals.reports === 0 && stats.totals.untriaged === 0) {
    return (
      <EmptyState
        icon={<BarChart3 />}
        title={`No reports in the last ${days} days`}
        body="Trends, top pages and breakdowns show up here once people record reports with your snippet."
      />
    );
  }
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Reports"
          value={stats.totals.reports}
          hint={`Recorded in the last ${days} days`}
          href={`${base}${project ? `?project=${seg(project)}` : ""}`}
        />
        <Stat
          label="High or critical"
          value={stats.totals.highSeverity}
          hint="As the summary rated them"
        />
        <Stat
          label="People reporting"
          value={stats.totals.users}
          hint="Signed-in users your snippet identified"
        />
        <Stat
          label="Untriaged"
          value={stats.totals.untriaged}
          hint="Finished reports nobody has triaged yet, of any date"
          href={`${base}?status=ended${project ? `&project=${seg(project)}` : ""}`}
        />
      </div>

      <Section
        title="Reports per day"
        description="Each day's reports by the severity the summary gave them, in UTC."
      >
        <SeverityChart daily={stats.daily} />
      </Section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Section
          title="Top pages"
          description="Where reports were recorded. Ids in paths are folded together."
        >
          <Ranked
            label="Top pages"
            empty="No pages yet."
            rows={stats.topPages.map((p) => ({
              key: p.page,
              text: p.page,
              count: p.reports,
              href: sessions({ page: p.page }),
            }))}
          />
        </Section>
        <Section
          title="Top failing requests"
          description="The failed request each report saw first, as method, path and status."
        >
          <Ranked
            label="Top failing requests"
            empty="No failed requests in these reports."
            rows={stats.topRequests.map((r) => ({
              key: r.request,
              text: r.request,
              count: r.reports,
            }))}
          />
        </Section>
      </div>

      {stats.delivery && (
        <Section
          title="Delivery health"
          description={`What the integrations did with the last ${days} days of reports.`}
        >
          <DeliveryHealth orgId={orgId} delivery={stats.delivery} />
        </Section>
      )}

      <Section
        title="Breakdown"
        description={`The most common values among ${number(total)}${total >= 1000 ? "+" : ""} sessions of the range. Open one to see its sessions.`}
      >
        <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
          {FACETS.filter((f) => facets[f]?.length).map((facet) => (
            <section key={facet} className="space-y-2">
              <h3 className="font-semibold">{FACET_LABEL[facet]}</h3>
              <Ranked
                label={FACET_LABEL[facet]}
                empty="Nothing recorded."
                rows={facets[facet].slice(0, 6).map((v) => ({
                  key: v.value,
                  text: v.value,
                  count: v.count,
                  href: sessions({ [facet]: v.value }),
                }))}
              />
            </section>
          ))}
        </div>
        {FACETS.every((f) => !facets[f]?.length) && (
          <p className="text-body text-muted-foreground">
            These sessions were recorded before the snippet sent its
            environment.
          </p>
        )}
      </Section>
    </>
  );
}

function Controls({ orgId }: { orgId: string }) {
  const projects = useProjects(orgId);
  const nav = useSessionParams();
  const ready = useHydrated();
  const select = (
    id: string,
    label: string,
    key: string,
    value: string,
    options: readonly (readonly [string, string])[],
  ) => (
    <div className="flex max-w-full min-w-0 flex-col gap-1 max-[25rem]:w-full">
      <label htmlFor={id} className="text-sm font-semibold">
        {label}
      </label>
      <select
        id={id}
        className={`${selectClass} min-w-44 max-w-full max-[25rem]:w-full`}
        value={value}
        disabled={!ready}
        onChange={(event) => nav.set(key, event.target.value)}
      >
        {options.map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    </div>
  );
  return (
    <div className="flex flex-wrap items-end gap-3">
      {select(
        "insights-range",
        "Range",
        "days",
        parseRange(nav.params.get("days")),
        INSIGHT_RANGES.map((r) => [r, `Last ${r} days`] as const),
      )}
      {projects.length > 1 &&
        select(
          "insights-project",
          "Project",
          "project",
          nav.params.get("project") ?? "",
          [
            ["", "All projects"],
            ...projects.map((p) => [p.id, p.name] as const),
          ],
        )}
      {nav.pending && (
        <p className="pb-2 text-sm text-muted-foreground">Updating…</p>
      )}
    </div>
  );
}

function Body({ orgId }: { orgId: string }) {
  const params = useSearchParams();
  const projects = useProjects(orgId);
  const days = parseRange(params.get("days"));
  const wanted = params.get("project") ?? undefined;
  const project = projects.some((p) => p.id === wanted) ? wanted : undefined;
  return (
    <>
      <Controls orgId={orgId} />
      <Suspense fallback={<ListSkeleton rows={6} />}>
        <Figures orgId={orgId} days={days} project={project} />
      </Suspense>
    </>
  );
}

export function InsightsView({ orgId }: { orgId: string }) {
  return (
    <>
      <PageHeader
        title="Insights"
        description="How many reports come in, how bad they are, where they come from and whether they reach your tools."
      />
      <Suspense fallback={<ListSkeleton rows={6} />}>
        <Body orgId={orgId} />
      </Suspense>
    </>
  );
}
