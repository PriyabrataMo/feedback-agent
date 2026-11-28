"use client";

import { useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { TableHead } from "@/components/ui/table";

type Value = string | number;

/** A column header that sorts. The arrow shows the active direction; on the others it appears on hover or focus. */
export function SortHead({
  label,
  direction,
  onSort,
  className,
  disabled,
}: {
  label: string;
  direction: "ascending" | "descending" | "none";
  onSort: () => void;
  className?: string;
  disabled?: boolean;
}) {
  const Icon =
    direction === "none"
      ? ArrowUpDown
      : direction === "descending"
        ? ArrowDown
        : ArrowUp;
  return (
    <TableHead className={className} aria-sort={direction}>
      <button
        type="button"
        onClick={onSort}
        disabled={disabled}
        className="group/sort -mx-1.5 inline-flex items-center gap-1 rounded-sm px-1.5 py-1 outline-none max-sm:min-h-11 hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
      >
        {label}
        <Icon
          aria-hidden="true"
          className={
            direction === "none"
              ? "size-3.5 opacity-0 group-hover/sort:opacity-60 group-focus-visible/sort:opacity-60"
              : "size-3.5"
          }
        />
      </button>
    </TableHead>
  );
}

/** Client-side sorting for a table: rows in, sorted rows and a header-cell factory out. */
export function useSort<T, K extends string>(
  rows: T[],
  by: Record<K, (row: T) => Value>,
  initial: { key: NoInfer<K>; desc?: boolean },
) {
  const [key, setKey] = useState<K>(initial.key);
  const [desc, setDesc] = useState(initial.desc ?? false);
  const pick = by[key];
  const sorted = [...rows].sort((a, b) => {
    const x = pick(a);
    const y = pick(b);
    const order =
      typeof x === "number" && typeof y === "number"
        ? x - y
        : String(x).localeCompare(String(y), undefined, { numeric: true });
    return desc ? -order : order;
  });

  function head(column: K, label: string, className?: string) {
    const active = column === key;
    return (
      <SortHead
        label={label}
        className={className}
        direction={active ? (desc ? "descending" : "ascending") : "none"}
        onSort={() => {
          setDesc(active ? !desc : false);
          setKey(column);
        }}
      />
    );
  }

  return { sorted, head };
}

export const time = (iso: string | null | undefined) =>
  iso ? Date.parse(iso) || 0 : 0;
