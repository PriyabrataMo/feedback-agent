"use client";

import { useTransition } from "react";
import { Button } from "@/components/ui/button";
import { changes } from "@/lib/query/changes";
import { run } from "./confirm";

export function RetryTicket({
  orgId,
  sessionId,
}: {
  orgId: string;
  sessionId: string;
}) {
  const [pending, start] = useTransition();
  return (
    <Button
      variant="outline"
      size="sm"
      disabled={pending}
      onClick={() =>
        start(async () => {
          await run(
            () => changes.retryTicket(orgId, sessionId),
            "Ticket queued",
          );
        })
      }
    >
      {pending ? "Queuing…" : "Retry ticket"}
    </Button>
  );
}
