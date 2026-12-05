"use client";

import { cn } from "@/lib/cn";

export type TabItem<T extends string> = {
  id: T;
  label: string;
  /** A count shown after the label. */
  count?: number;
};

const tabId = (id: string) => `tab-${id}`;
const panelId = (id: string) => `panel-${id}`;

/**
 * The row of tabs. Only the chosen one is in the tab order; the arrow keys, Home and End move between them.
 * Tabs wrap onto a second line rather than scroll: a scrolled row hid the last tabs with no sign they were there.
 */
export function TabList<T extends string>({
  label,
  tabs,
  value,
  onChange,
  className,
}: {
  label: string;
  tabs: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
}) {
  function onKeyDown(event: React.KeyboardEvent) {
    const at = tabs.findIndex((tab) => tab.id === value);
    const next =
      event.key === "ArrowRight"
        ? (at + 1) % tabs.length
        : event.key === "ArrowLeft"
          ? (at - 1 + tabs.length) % tabs.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? tabs.length - 1
              : -1;
    if (next < 0) return;
    event.preventDefault();
    onChange(tabs[next]!.id);
    document.getElementById(tabId(tabs[next]!.id))?.focus();
  }
  return (
    <div
      role="tablist"
      aria-label={label}
      onKeyDown={onKeyDown}
      className={cn(
        "flex flex-wrap gap-x-0.5 border-b border-border",
        className,
      )}
    >
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          id={tabId(tab.id)}
          aria-selected={tab.id === value}
          aria-controls={panelId(tab.id)}
          tabIndex={tab.id === value ? 0 : -1}
          onClick={() => onChange(tab.id)}
          className={cn(
            "-mb-px shrink-0 border-b-2 px-2.5 py-2 text-sm font-semibold whitespace-nowrap outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring",
            tab.id === value
              ? "border-primary text-primary"
              : "border-transparent text-muted-foreground hover:text-foreground",
          )}
        >
          {tab.label}
          {tab.count !== undefined && (
            <span className="ml-1.5 font-normal tabular-nums">{tab.count}</span>
          )}
        </button>
      ))}
    </div>
  );
}

export function TabPanel({
  id,
  className,
  children,
}: {
  id: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      role="tabpanel"
      id={panelId(id)}
      aria-labelledby={tabId(id)}
      className={className}
    >
      {children}
    </div>
  );
}
