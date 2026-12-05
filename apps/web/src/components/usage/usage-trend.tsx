"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  ReferenceLine,
  XAxis,
  YAxis,
} from "recharts";
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from "@/components/ui/chart";
import {
  formatCount,
  formatMinutes,
  periodLabel,
  type UsageTrendPoint,
} from "@/lib/usage";

const CONFIG: ChartConfig = {
  reports: { label: "Reports", color: "var(--primary)" },
};

/**
 * Reports per month for the last six, with the plan's included reports as a dashed line. Built like the Insights
 * chart: one axis, a tooltip per month, and the same figures as a table for anyone who cannot use the picture.
 */
export function UsageTrend({
  trend,
  included,
}: {
  trend: UsageTrendPoint[];
  included: number | null;
}) {
  return (
    <div className="space-y-3">
      <ChartContainer
        config={CONFIG}
        className="aspect-auto h-56 w-full"
        role="img"
        aria-label={`Reports per month, the last ${trend.length} months${
          included === null ? "" : `, against ${formatCount(included)} included`
        }. The table below has the figures.`}
      >
        <BarChart data={trend} margin={{ top: 8, right: 8, left: -12 }}>
          <CartesianGrid vertical={false} />
          <XAxis
            dataKey="period"
            tickLine={false}
            axisLine={false}
            tickMargin={8}
            tickFormatter={(value: string) => periodLabel(value, "short")}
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
                labelFormatter={(label) => periodLabel(String(label))}
              />
            }
          />
          {included !== null && (
            <ReferenceLine
              y={included}
              stroke="var(--muted-foreground)"
              strokeDasharray="4 4"
              ifOverflow="extendDomain"
              label={{
                value: `${formatCount(included)} included`,
                position: "insideTopRight",
                fill: "var(--muted-foreground)",
                fontSize: 12,
              }}
            />
          )}
          <Bar
            dataKey="reports"
            fill="var(--color-reports)"
            radius={[4, 4, 0, 0]}
            maxBarSize={48}
            isAnimationActive={false}
          />
        </BarChart>
      </ChartContainer>
      <details className="rounded-md border border-border">
        <summary className="cursor-pointer rounded-md px-3 py-2 text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">
          Show as a table
        </summary>
        <div className="border-t border-border">
          <table className="w-full text-sm">
            <caption className="sr-only">Usage per month</caption>
            <thead>
              <tr className="text-left text-muted-foreground">
                <th scope="col" className="px-3 py-1.5 font-medium">
                  Month
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Reports
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Sessions
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  Voice
                </th>
              </tr>
            </thead>
            <tbody>
              {[...trend].reverse().map((row) => (
                <tr key={row.period} className="border-t border-border">
                  <th scope="row" className="px-3 py-1.5 text-left font-normal">
                    {periodLabel(row.period)}
                  </th>
                  <td className="px-3 py-1.5 text-right tabular-nums">
                    {formatCount(row.reports)}
                  </td>
                  <td className="px-3 py-1.5 text-right tabular-nums">
                    {formatCount(row.sessions)}
                  </td>
                  <td className="px-3 py-1.5 text-right tabular-nums">
                    {formatMinutes(row.voiceSeconds)}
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
