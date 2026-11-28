"use client";

import { useTransition } from "react";
import { leaveOrg } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { clearQueries } from "@/lib/query/client";
import { changes } from "@/lib/query/changes";
import { ConfirmButton, run } from "./confirm";
import { Form } from "./until-hydrated";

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
  return (
    <Form
      className="flex flex-wrap items-end gap-2"
      action={(form) =>
        start(async () => {
          await run(
            () =>
              changes.renameOrg(orgId, String(form.get("name") ?? "").trim()),
            "Organisation renamed",
          );
        })
      }
    >
      <div className="space-y-1.5">
        <Label htmlFor="org-rename">Organisation name</Label>
        <Input
          id="org-rename"
          name="name"
          required
          minLength={2}
          maxLength={80}
          defaultValue={name}
          disabled={!canEdit || pending}
          className="w-72"
        />
      </div>
      {canEdit && (
        <Button type="submit" disabled={pending}>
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
      variant="outline"
      size="default"
      label="Leave organisation"
      title={`Leave ${name}?`}
      body="You lose access to its projects and sessions. Someone will have to invite you again to come back."
      confirm="Leave"
      action={async () => {
        const result = await leaveOrg(orgId, userId);
        // Left (the action redirects, so there is no answer): what the browser remembers is out of date.
        if (!result || result.ok) clearQueries();
        return result;
      }}
    />
  );
}
