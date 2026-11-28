"use client";

import Link from "next/link";
import { useTransition } from "react";
import { toast } from "sonner";
import { Lozenge } from "@/components/app/bits";
import { ConfirmButton } from "@/components/app/confirm";
import { LocalTime } from "@/components/app/local-time";
import { Button } from "@/components/ui/button";
import { friendlyError } from "@/lib/delivery-text";
import { changes } from "@/lib/query/changes";
import { GitHubMark, LinearMark } from "./logos";
import { TestLine } from "./test-result";
import { AUTH_LABEL, PROVIDER_LABEL, type Connection } from "./types";

/** What happens to the credentials when the connection is removed, in words, by how they were given. */
function revoking(connection: Connection) {
  if (connection.auth === "oauth")
    return "Showbug asks Linear to revoke its access.";
  if (connection.auth === "app")
    return "The GitHub App stays installed on GitHub: remove it there if you no longer want it.";
  return `The ${connection.auth === "pat" ? "token" : "key"} is only forgotten here: revoke it in ${PROVIDER_LABEL[connection.kind]} too.`;
}

function TestButton({
  orgId,
  connection,
}: {
  orgId: string;
  connection: Connection;
}) {
  const [pending, start] = useTransition();
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await changes.testConnection(orgId, connection.id);
          if (!result.ok) toast.error(result.error);
          else if (result.data.ok)
            toast.success(`Test passed in ${result.data.latencyMs} ms`);
          else toast.error(`Test failed: ${result.data.error ?? "no answer"}`);
        })
      }
    >
      {pending ? "Testing…" : "Test connection"}
    </Button>
  );
}

/** One Linear workspace or GitHub account the organisation has connected, and who sends reports through it. */
export function ConnectionCard({
  orgId,
  connection,
  canEdit,
}: {
  orgId: string;
  connection: Connection;
  canEdit: boolean;
}) {
  const provider = PROVIDER_LABEL[connection.kind];
  const used = connection.usedBy ?? [];
  // One entry per project, even when it has more than one destination sending through this connection.
  const projects = [...new Map(used.map((u) => [u.projectId, u])).values()];
  const Mark = connection.kind === "linear" ? LinearMark : GitHubMark;
  return (
    <div className="space-y-3 rounded-card border border-border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="flex items-center gap-2 font-semibold">
              <Mark className="size-4" />
              {provider}
            </h3>
            <Lozenge tone={connection.status === "active" ? "green" : "red"}>
              {connection.status === "active"
                ? "Connected"
                : "Needs reconnecting"}
            </Lozenge>
          </div>
          <p className="text-sm text-muted-foreground">
            Connected as{" "}
            <span className="font-medium text-foreground">
              {connection.account.name || "—"}
            </span>{" "}
            · {AUTH_LABEL[connection.auth]} · since{" "}
            <LocalTime iso={connection.createdAt} dateOnly />
          </p>
          <p className="text-sm text-muted-foreground">
            {used.length === 0 ? (
              "No project sends reports through it yet."
            ) : (
              <>
                Used by{" "}
                {projects.map((use, index) => (
                  <span key={use.projectId}>
                    {index > 0 && ", "}
                    <Link
                      href={`/dashboard/${orgId}/projects/${use.projectId}/integrations`}
                      className="font-medium text-primary underline-offset-2 hover:underline"
                    >
                      {use.projectName}
                    </Link>
                  </span>
                ))}
                .
              </>
            )}
          </p>
          {connection.status === "error" && (
            <p className="text-sm text-destructive">
              {provider} refused its credentials
              {connection.health.lastError
                ? `: ${friendlyError(connection.health.lastError)}`
                : "."}{" "}
              Reports sent through it are not delivered until it is connected
              again. Disconnect it and connect {provider} again.
            </p>
          )}
          <TestLine test={connection.health.lastTest} />
        </div>
        {canEdit && (
          <div className="flex flex-wrap items-center gap-1">
            <TestButton orgId={orgId} connection={connection} />
            <ConfirmButton
              label="Disconnect"
              variant="destructive-outline"
              title={`Disconnect ${provider}${connection.account.name ? ` (${connection.account.name})` : ""}?`}
              body={
                <>
                  {used.length === 0
                    ? "Nothing sends through it, so no project is affected. "
                    : `Every project's integration that sends through it stops and is removed (${projects.map((u) => u.projectName).join(", ")}), and what was waiting to be sent is cancelled. `}
                  Issues already created stay where they are.{" "}
                  {revoking(connection)}
                </>
              }
              confirm="Disconnect"
              done="Disconnected"
              action={() => changes.disconnectConnection(orgId, connection.id)}
            />
          </div>
        )}
      </div>
    </div>
  );
}
