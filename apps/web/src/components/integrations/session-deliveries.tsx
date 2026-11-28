"use client";

import { Lozenge } from "@/components/app/bits";
import { useApi } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { DELIVERY_STATUS, Outcome, Retry, tries } from "./delivery-log";
import { KIND_LABEL } from "./types";

/** Where this one report was sent, and how that went. Nothing is shown when it went nowhere. */
export function SessionDeliveries({
  orgId,
  projectId,
  sessionId,
  canEdit,
}: {
  orgId: string;
  projectId: string;
  sessionId: string;
  canEdit: boolean;
}) {
  const { deliveries } = useApi(Q.deliveries(orgId, projectId));
  const mine = deliveries.filter((d) => d.sessionId === sessionId && !d.test);
  if (mine.length === 0) return null;
  const ids = { orgId, projectId };
  return (
    <div className="space-y-1.5">
      <h3 className="text-sm font-semibold text-muted-foreground">Sent to</h3>
      <ul className="divide-y divide-border rounded-md border border-border">
        {mine.map((d) => {
          const [tone, label] = DELIVERY_STATUS[d.status];
          return (
            <li
              key={d.id}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
            >
              <span className="font-medium">{KIND_LABEL[d.kind]}</span>
              <Lozenge tone={tone}>{label}</Lozenge>
              <span className="text-sm text-muted-foreground tabular-nums">
                {tries(d)}
              </span>
              <span className="min-w-0 flex-1 text-sm">
                <Outcome d={d} />
              </span>
              {canEdit && d.status === "dead" && (
                <Retry ids={ids} delivery={d} />
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
