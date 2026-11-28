"use client";

import { useRouter } from "next/navigation";
import { changes } from "@/lib/query/changes";
import { ConfirmButton } from "./confirm";

/** For admins and owners: the caller checks the role, and the API refuses anyone else. */
export function DeleteSession({
  orgId,
  sessionId,
}: {
  orgId: string;
  sessionId: string;
}) {
  const router = useRouter();
  return (
    <ConfirmButton
      label="Delete session"
      title="Delete this session?"
      body="The screen recording, page replay, transcript, summary and ticket log are deleted for good. Tickets already created in Linear or GitHub stay where they are."
      confirm="Delete session"
      done="Session deleted"
      variant="destructive-outline"
      action={async () => {
        const result = await changes.deleteSession(orgId, sessionId);
        if (result.ok) router.push(`/dashboard/${orgId}/sessions`);
        return result;
      }}
    />
  );
}
