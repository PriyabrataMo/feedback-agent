import { Lozenge, type Tone } from "@/components/app/bits";
import type { SessionDetail } from "@/lib/platform";

const SEVERITY: Record<string, [Tone, string]> = {
  critical: ["red", "Critical"],
  high: ["red", "High"],
  medium: ["yellow", "Medium"],
  low: ["neutral", "Low"],
};

const FREQUENCY: Record<string, string> = {
  always: "Every time",
  sometimes: "Sometimes",
  once: "Happened once",
};

export function SeverityLozenge({ severity }: { severity?: string | null }) {
  const [tone, label] = SEVERITY[severity ?? ""] ?? [];
  return tone ? <Lozenge tone={tone}>{label}</Lozenge> : null;
}

/** Severity, area and how often, as chips under the title. Nothing is shown for what the summary left out. */
export function SessionChips({ session }: { session: SessionDetail }) {
  const frequency = FREQUENCY[session.frequency ?? ""];
  if (!session.severity && !session.area && !frequency) return null;
  return (
    <ul className="flex flex-wrap items-center gap-2" aria-label="Report">
      {session.severity && (
        <li>
          <SeverityLozenge severity={session.severity} />
        </li>
      )}
      {session.area && (
        <li>
          <Lozenge>{session.area}</Lozenge>
        </li>
      )}
      {frequency && (
        <li>
          <Lozenge>{frequency}</Lozenge>
        </li>
      )}
    </ul>
  );
}

function Behaviour({ label, text }: { label: string; text?: string | null }) {
  if (!text) return null;
  return (
    <div>
      <dt className="text-sm font-semibold text-muted-foreground">{label}</dt>
      <dd className="mt-0.5">{text}</dd>
    </div>
  );
}

/** What the summary wrote: the story, what was expected, what happened, what is still unclear. */
export function SummaryCard({
  session,
  waiting,
}: {
  session: SessionDetail;
  /** The summary is still being written. */
  waiting: boolean;
}) {
  if (waiting) {
    return (
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Summary</h2>
        <div role="status" aria-busy="true" className="space-y-2">
          <p className="text-muted-foreground">Summarising…</p>
          <div className="h-4 w-full animate-pulse rounded bg-muted" />
          <div className="h-4 w-4/5 animate-pulse rounded bg-muted" />
          <div className="h-4 w-3/5 animate-pulse rounded bg-muted" />
        </div>
      </section>
    );
  }
  if (!session.summary)
    return (
      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Summary</h2>
        <p className="text-muted-foreground">
          {session.status === "active"
            ? "Still recording. The summary is written when the report ends."
            : "No summary was written for this report. The transcript and replay show what happened."}
        </p>
      </section>
    );
  return (
    <section className="space-y-4">
      <h2 className="text-lg font-semibold">Summary</h2>
      <p className="max-w-3xl">{session.summary}</p>
      {(session.expected || session.actual) && (
        <dl className="grid gap-4 sm:grid-cols-2">
          <Behaviour label="Expected" text={session.expected} />
          <Behaviour label="Actual" text={session.actual} />
        </dl>
      )}
      {!!session.missingInfo?.length && (
        <div>
          <p className="text-sm font-semibold text-muted-foreground">
            Still unclear
          </p>
          <ul className="mt-0.5 list-disc space-y-0.5 pl-5">
            {session.missingInfo.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
