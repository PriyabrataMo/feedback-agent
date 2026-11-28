export type Row = Record<string, unknown>;

/** Any token-shaped string prints as sbp_…last4, so a secret never reaches a terminal or a log. */
export const redact = (s: string) =>
  s.replace(/sbp_[A-Za-z0-9_-]{43}/g, (t) => `sbp_…${t.slice(-4)}`);

export const isRow = (v: unknown): v is Row =>
  typeof v === "object" && v !== null && !Array.isArray(v);

export const cell = (v: unknown): string =>
  v === null || v === undefined || v === ""
    ? "-"
    : Array.isArray(v)
      ? v.map(cell).join(", ") || "-"
      : typeof v === "object"
        ? JSON.stringify(v)
        : String(v);

/** The first present value among dotted paths, e.g. "config.url|config.repo". */
const get = (row: Row, paths: string): unknown => {
  for (const path of paths.split("|")) {
    const v = path
      .split(".")
      .reduce<unknown>((o, k) => (isRow(o) ? o[k] : undefined), row);
    if (v !== null && v !== undefined && v !== "") return v;
  }
  return undefined;
};

export const grid = (head: string[], rows: string[][], indent = "") => {
  const w = head.map((h, i) =>
    Math.max(h.length, ...rows.map((r) => r[i].length)),
  );
  return [head, ...rows]
    .map(
      (r) =>
        indent +
        r
          .map((c, i) => c.padEnd(w[i]))
          .join("  ")
          .trimEnd(),
    )
    .join("\n");
};

const flat = (v: unknown) => !isRow(v) && !(Array.isArray(v) && v.some(isRow));

export const rowsTable = (
  rows: Row[],
  cols?: Record<string, string>,
  indent = "",
) => {
  const first = rows[0] ?? {};
  const spec =
    cols ??
    Object.fromEntries(
      Object.keys(first)
        .filter((k) => flat(first[k]))
        .map((k) => [k.toUpperCase(), k]),
    );
  const paths = Object.values(spec);
  return grid(
    Object.keys(spec),
    rows.map((r) => paths.map((p) => cell(get(r, p)))),
    indent,
  );
};

/** `key: value` lines; nested objects indent, arrays of objects become tables. */
export const kv = (o: Row, indent = ""): string => {
  const keys = Object.keys(o).filter((k) => o[k] !== undefined);
  const w = Math.max(...keys.map((k) => k.length)) + 2;
  return keys
    .map((k) => {
      const v = o[k];
      if (Array.isArray(v) && v.length && v.every(isRow))
        return `${indent}${k}:\n${rowsTable(v, undefined, indent + "  ")}`;
      if (isRow(v) && Object.keys(v).length)
        return `${indent}${k}:\n${kv(v, indent + "  ")}`;
      return `${indent}${`${k}:`.padEnd(w)}${cell(v)}`;
    })
    .join("\n");
};

/** A list answer as a table (or plain lines for strings), plus a hint when more pages exist. */
export const list = (d: Row, items: string, cols?: Record<string, string>) => {
  const rows = Array.isArray(d[items]) ? d[items] : [];
  const body = !rows.length
    ? "(none)"
    : rows.every(isRow)
      ? rowsTable(rows, cols)
      : rows.map(cell).join("\n");
  return typeof d.nextCursor === "string"
    ? `${body}\nmore: --cursor ${d.nextCursor} (or --all)`
    : body;
};
