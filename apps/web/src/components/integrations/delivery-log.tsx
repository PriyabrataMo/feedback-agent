"use client";

import Link from "next/link";
import { useTransition } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { retryDelivery } from "@/app/dashboard/[orgId]/projects/[projectId]/integrations/actions";
import { EmptyState, Lozenge } from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { KIND_LABEL, type Delivery } from "./types";

type Ids = { orgId: string; projectId: string };

const STATUS: Record<
  Delivery["status"],
  ["green" | "yellow" | "red" | "neutral" | "blue", string]
> = {
  pending: ["yellow", "Pending"],
  running: ["blue", "Sending"],
  succeeded: ["green", "Delivered"],
  dead: ["red", "Failed"],
  cancelled: ["neutral", "Cancelled"],
};

function Retry({ ids, delivery }: { ids: Ids; delivery: Delivery }) {
  const router = useRouter();
  const [pending, start] = useTransition();
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await retryDelivery(
            ids.orgId,
            ids.projectId,
            delivery.id,
          );
          if (result.ok) {
            toast.success("Queued again");
            router.refresh();
          } else toast.error(result.error);
        })
      }
    >
      {pending ? "Queuing…" : "Retry"}
    </Button>
  );
}

export function DeliveryLog({
  ids,
  deliveries,
  canEdit,
}: {
  ids: Ids;
  deliveries: Delivery[];
  canEdit: boolean;
}) {
  if (deliveries.length === 0) {
    return (
      <div className="p-5">
        <EmptyState
          title="No deliveries yet"
          body="When a report finishes, each connected integration gets a delivery here."
        />
      </div>
    );
  }
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Destination</TableHead>
          <TableHead>Event</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Attempts</TableHead>
          <TableHead>Result</TableHead>
          <TableHead />
        </TableRow>
      </TableHeader>
      <TableBody>
        {deliveries.map((d) => {
          const [tone, label] = STATUS[d.status];
          return (
            <TableRow key={d.id}>
              <TableCell className="whitespace-nowrap">
                <LocalTime iso={d.createdAt} />
              </TableCell>
              <TableCell>{KIND_LABEL[d.kind]}</TableCell>
              <TableCell>
                <Link
                  className="sb-code text-primary underline-offset-2 hover:underline"
                  href={`/dashboard/${ids.orgId}/sessions/${d.sessionId}`}
                >
                  {d.event}
                </Link>
              </TableCell>
              <TableCell>
                <Lozenge tone={tone}>{label}</Lozenge>
              </TableCell>
              <TableCell>
                {d.attempts}/{d.maxAttempts}
              </TableCell>
              <TableCell className="max-w-80 text-sm">
                {d.externalUrl ? (
                  <a
                    href={d.externalUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="text-primary underline-offset-2 hover:underline"
                  >
                    {d.externalId ?? "Open"}
                  </a>
                ) : d.lastError ? (
                  <span className="text-destructive">{d.lastError}</span>
                ) : d.lastCode ? (
                  `HTTP ${d.lastCode}`
                ) : null}
                {d.status === "pending" && d.nextAttemptAt && (
                  <span className="block text-muted-foreground">
                    Next try <LocalTime iso={d.nextAttemptAt} />
                  </span>
                )}
              </TableCell>
              <TableCell className="text-right">
                {canEdit && d.status === "dead" && (
                  <Retry ids={ids} delivery={d} />
                )}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
