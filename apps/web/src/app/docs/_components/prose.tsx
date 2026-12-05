import { cn } from "@/lib/cn";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

/** A titled section. Its id is the anchor the on-page contents links to. */
export function Section({
  id,
  title,
  children,
}: {
  id: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section
      id={id}
      aria-labelledby={`${id}-title`}
      className="scroll-mt-24 space-y-4"
    >
      <h2
        id={`${id}-title`}
        className="font-display text-2xl font-bold tracking-tight"
      >
        <a href={`#${id}`} className="hover:underline underline-offset-4">
          {title}
        </a>
      </h2>
      {children}
    </section>
  );
}

export function H3({ children }: { children: React.ReactNode }) {
  return <h3 className="pt-2 text-lg font-semibold">{children}</h3>;
}

/** Inline code. */
export function C({ children }: { children: React.ReactNode }) {
  return (
    <code className="sb-code rounded bg-muted px-1.5 py-0.5 text-[0.875em] [overflow-wrap:anywhere]">
      {children}
    </code>
  );
}

export function A({
  href,
  children,
}: {
  href: string;
  children: React.ReactNode;
}) {
  return (
    <a
      href={href}
      className="font-medium text-primary underline underline-offset-2 hover:no-underline"
    >
      {children}
    </a>
  );
}

const TONES = {
  note: "border-primary/40 bg-primary/5",
  warn: "border-amber-500/50 bg-amber-500/10",
  soon: "border-border bg-muted/60",
} as const;

/** A highlighted aside: a note, a warning, or a feature that is not built yet. */
export function Callout({
  tone = "note",
  title,
  children,
}: {
  tone?: keyof typeof TONES;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div
      role="note"
      className={cn("space-y-1 rounded-md border-l-4 border p-4", TONES[tone])}
    >
      <p className="font-semibold">{title}</p>
      <div className="space-y-2 text-base leading-7">{children}</div>
    </div>
  );
}

export function ComingSoon() {
  return (
    <span className="ml-1 inline-flex rounded-sm border border-border bg-muted px-1.5 py-0.5 align-middle text-xs font-semibold tracking-wide text-muted-foreground uppercase">
      Coming soon
    </span>
  );
}

export function Ul({ children }: { children: React.ReactNode }) {
  return <ul className="list-disc space-y-2 pl-6">{children}</ul>;
}

export function Ol({ children }: { children: React.ReactNode }) {
  return <ol className="list-decimal space-y-3 pl-6">{children}</ol>;
}

/** A simple reference table: header row, then rows of cells. */
export function RefTable({
  head,
  rows,
}: {
  head: string[];
  rows: React.ReactNode[][];
}) {
  return (
    <div className="overflow-x-auto rounded-md border border-border">
      <Table className="text-sm">
        <TableHeader>
          <TableRow>
            {head.map((h) => (
              <TableHead key={h} className="font-semibold">
                {h}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, i) => (
            <TableRow key={i}>
              {row.map((cell, j) => (
                <TableCell key={j} className="align-top whitespace-normal">
                  {cell}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
