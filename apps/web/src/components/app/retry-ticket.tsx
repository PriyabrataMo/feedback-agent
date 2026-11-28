"use client";

import { useTransition } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { changes } from "@/lib/query/changes";

/**
 * Sends the session to what it has not reached: a failed delivery again, and each connected destination that
 * never got it (the session ended before that was set up).
 */
export function RetryTicket({
  orgId,
  sessionId,
  label = "Retry ticket",
}: {
  orgId: string;
  sessionId: string;
  label?: string;
}) {
  const [pending, start] = useTransition();
  return (
    <Button
      variant="outline"
      size="sm"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await changes.retryTicket(orgId, sessionId);
          if (!result.ok) toast.error(result.error);
          else if (result.data.queued === 0)
            toast.info(
              "There is nothing to send it to. Connect a tracker for this project first.",
            );
          else
            toast.success(
              `Queued for ${result.data.queued} destination${result.data.queued === 1 ? "" : "s"}`,
            );
        })
      }
    >
      {pending ? "Queuing…" : label}
    </Button>
  );
}
