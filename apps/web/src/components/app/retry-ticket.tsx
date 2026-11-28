"use client";

import { useTransition } from "react";
import { retryTicket } from "@/app/actions";
import { Button } from "@/components/ui/button";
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
          await run(() => retryTicket(orgId, sessionId), "Ticket queued");
        })
      }
    >
      {pending ? "Queuing…" : "Retry ticket"}
    </Button>
  );
}
