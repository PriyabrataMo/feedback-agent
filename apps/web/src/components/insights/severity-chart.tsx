"use client";

import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts";
import {
  ChartContainer,
  ChartLegend,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from "@/components/ui/chart";
import { SEVERITY_LABEL, type StatsDay } from "@/lib/insights";

/** Stacked from the baseline: the least severe at the bottom, the reports nobody rated on top. */
const ORDER = ["low", "medium", "high", "critical", "unknown"] as const;

const CONFIG: ChartConfig = Object.fromEntries(
  ORDER.map((key) => [
    key,
    { label: SEVERITY_LABEL[key], color: `var(--sev-${key})` },
  ]),
);

const day = (iso: string, style: "short" | "long" = "short") =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    ...(style === "long" && { weekday: "short" }),
  });

/**
 * Reports per day, stacked by severity. One axis (a count), a legend that names every series, a tooltip per day,
 * and the same figures as a table for anyone who cannot use the picture.
 */
export function SeverityChart({ daily }: { daily: StatsDay[] }) {
  const top = ORDER.length - 1;
  return (
    <div className="space-y-3">
      <ChartLegend config={CONFIG} />
      <ChartContainer
        config={CONFIG}
        className="aspect-auto h-64 w-full"
        role="img"
        aria-label={`Reports per day by severity, ${daily.length} days. The table below has the figures.`}
      >
        <BarChart data={daily} margin={{ top: 4, right: 4, left: -12 }}>
          <CartesianGrid vertical={false} />
          <XAxis
            dataKey="date"
            tickLine={false}
            axisLine={false}
            tickMargin={8}
            minTickGap={24}
            tickFormatter={(value: string) => day(value)}
          />
          <YAxis
            allowDecimals={false}
            tickLine={false}
            axisLine={false}
            width={40}
          />
          <ChartTooltip
            cursor
            content={
              <ChartTooltipContent
                hideZero
                labelFormatter={(label) => day(String(label), "long")}
              />
            }
          />
          {ORDER.map((key, i) => (
            <Bar
              key={key}
              dataKey={key}
              stackId="severity"
              fill={`var(--color-${key})`}
              // A 2px surface gap between stacked segments; only the top of the stack is rounded.
              stroke="var(--card)"
              strokeWidth={2}
              radius={i === top ? [4, 4, 0, 0] : 0}
              maxBarSize={32}
              isAnimationActive={false}
            />
          ))}
        </BarChart>
      </ChartContainer>
      <details className="rounded-md border border-border">
        <summary className="cursor-pointer rounded-md px-3 py-2 text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">
          Show as a table
        </summary>
        <div
          // A scrolling region is reached with the keyboard too.
          tabIndex={0}
          role="region"
          aria-label="Reports per day by severity, as a table"
          className="max-h-72 overflow-auto border-t border-border outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <table className="w-full text-sm">
            <caption className="sr-only">Reports per day by severity</caption>
            <thead className="sticky top-0 bg-card">
              <tr className="text-left text-muted-foreground">
                <th scope="col" className="px-3 py-1.5 font-medium">
                  Day
                </th>
                {[...ORDER].reverse().map((key) => (
                  <th
                    key={key}
                    scope="col"
                    className="px-3 py-1.5 text-right font-medium"
                  >
                    {SEVERITY_LABEL[key]}
                  </th>
                ))}
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Total
                </th>
              </tr>
            </thead>
            <tbody>
              {[...daily].reverse().map((row) => (
                <tr key={row.date} className="border-t border-border">
                  <th scope="row" className="px-3 py-1.5 text-left font-normal">
                    {day(row.date, "long")}
                  </th>
                  {[...ORDER].reverse().map((key) => (
                    <td
                      key={key}
                      className="px-3 py-1.5 text-right tabular-nums"
                    >
                      {row[key]}
                    </td>
                  ))}
                  <td className="px-3 py-1.5 text-right font-medium tabular-nums">
                    {row.total}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
