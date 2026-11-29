"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";
import { leaveOrg } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { clearQueries } from "@/lib/query/client";
import { changes } from "@/lib/query/changes";
import { ConfirmButton } from "./confirm";
import { Field } from "./field";
import { Form } from "./until-hydrated";
import { fresh } from "@/lib/stale-build";

export function RenameOrg({
  orgId,
  name,
  canEdit,
}: {
  orgId: string;
  name: string;
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <Form
      className="flex flex-wrap items-start gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        const next = String(
          new FormData(event.currentTarget).get("name") ?? "",
        ).trim();
        setError(null);
        start(async () => {
          const result = await changes.renameOrg(orgId, next);
          if (!result.ok) return setError(result.error);
          toast.success("Organisation renamed");
        });
      }}
    >
      <Field id="org-rename" label="Organisation name" error={error}>
        {(control) => (
          <Input
            {...control}
            name="name"
            required
            minLength={2}
            maxLength={80}
            defaultValue={name}
            disabled={!canEdit || pending}
            className="w-72 max-w-full"
          />
        )}
      </Field>
      {canEdit && (
        <Button type="submit" disabled={pending} className="mt-6">
          {pending ? "Saving…" : "Save"}
        </Button>
      )}
    </Form>
  );
}

export function LeaveOrg({
  orgId,
  userId,
  name,
}: {
  orgId: string;
  userId: string;
  name: string;
}) {
  return (
    <ConfirmButton
      variant="destructive-outline"
      size="default"
      label="Leave organisation"
      title={`Leave ${name}?`}
      body="You lose access to its projects and sessions. Someone will have to invite you again to come back."
      confirm="Leave"
      action={async () => {
        const result = await fresh(leaveOrg)(orgId, userId);
        // Left (the action redirects, so there is no answer): what the browser remembers is out of date.
        if (!result || result.ok) clearQueries();
        return result;
      }}
    />
  );
}
