"use client";

import * as React from "react";
import * as RechartsPrimitive from "recharts";
import { cn } from "@/lib/cn";

/**
 * shadcn/ui's chart primitives for recharts: a container that turns a config into CSS variables (`--color-<key>`)
 * so marks are coloured by role, a tooltip and a legend that read their names from the same config.
 */
export type ChartConfig = Record<
  string,
  { label: React.ReactNode; color: string }
>;

const ChartContext = React.createContext<{ config: ChartConfig } | null>(null);

function useChart() {
  const context = React.useContext(ChartContext);
  if (!context)
    throw new Error("useChart must be used within a <ChartContainer />");
  return context;
}

export function ChartContainer({
  id,
  className,
  children,
  config,
  ...props
}: React.ComponentProps<"div"> & {
  config: ChartConfig;
  children: React.ComponentProps<
    typeof RechartsPrimitive.ResponsiveContainer
  >["children"];
}) {
  const uniqueId = React.useId();
  const chartId = `chart-${id ?? uniqueId.replace(/:/g, "")}`;
  const vars = Object.fromEntries(
    Object.entries(config).map(([key, item]) => [`--color-${key}`, item.color]),
  ) as React.CSSProperties;
  return (
    <ChartContext.Provider value={{ config }}>
      <div
        data-slot="chart"
        data-chart={chartId}
        style={vars}
        className={cn(
          "flex aspect-video justify-center text-xs [&_.recharts-cartesian-axis-tick_text]:fill-muted-foreground [&_.recharts-cartesian-grid_line]:stroke-border/60 [&_.recharts-rectangle.recharts-tooltip-cursor]:fill-muted [&_.recharts-surface]:outline-hidden",
          className,
        )}
        {...props}
      >
        <RechartsPrimitive.ResponsiveContainer>
          {children}
        </RechartsPrimitive.ResponsiveContainer>
      </div>
    </ChartContext.Provider>
  );
}

export const ChartTooltip = RechartsPrimitive.Tooltip;

type TooltipItem = {
  dataKey?: string | number | ((obj: unknown) => unknown);
  name?: string | number;
  value?: number | string | readonly (number | string)[];
  color?: string;
};

export function ChartTooltipContent({
  active,
  payload,
  label,
  labelFormatter,
  hideZero = false,
}: {
  active?: boolean;
  payload?: readonly TooltipItem[];
  label?: React.ReactNode;
  labelFormatter?: (label: React.ReactNode) => React.ReactNode;
  /** Leave out the series that are 0 at this point. */
  hideZero?: boolean;
}) {
  const { config } = useChart();
  if (!active || !payload?.length) return null;
  const rows = payload.filter((item) => !hideZero || Number(item.value) !== 0);
  return (
    <div className="grid min-w-36 gap-1.5 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-md">
      <div className="font-medium">
        {labelFormatter ? labelFormatter(label) : label}
      </div>
      {rows.length === 0 ? (
        <div className="text-muted-foreground">Nothing</div>
      ) : (
        rows.map((item) => {
          const key = String(item.dataKey ?? item.name ?? "");
          return (
            <div key={key} className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="size-2.5 shrink-0 rounded-[2px]"
                style={{ background: `var(--color-${key})` }}
              />
              <span className="flex-1 text-muted-foreground">
                {config[key]?.label ?? item.name}
              </span>
              <span className="font-mono font-medium tabular-nums text-foreground">
                {Number(item.value).toLocaleString("en-US")}
              </span>
            </div>
          );
        })
      )}
    </div>
  );
}

/** The series names beside their colour, in the config's order: identity is never colour alone. */
export function ChartLegend({
  config,
  className,
}: {
  config: ChartConfig;
  className?: string;
}) {
  return (
    <ul
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground",
        className,
      )}
    >
      {Object.entries(config).map(([key, item]) => (
        <li key={key} className="flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className="size-2.5 shrink-0 rounded-[2px]"
            // The colour itself, not `--color-<key>`: that variable is set by ChartContainer, and a legend sits
            // beside the chart, outside it, where the swatches drew nothing.
            style={{ background: item.color }}
          />
          {item.label}
        </li>
      ))}
    </ul>
  );
}
