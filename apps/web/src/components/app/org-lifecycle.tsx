"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";
import { deleteOrg } from "@/app/actions";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { changes } from "@/lib/query/changes";
import { clearQueries } from "@/lib/query/client";
import { useApi } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { parseDays, plural } from "@/lib/retention";
import { Field } from "./field";
import { Form } from "./until-hydrated";

/**
 * How long the organisation keeps its sessions. For admins and owners: the caller checks the role and the API
 * refuses anyone else. The button is not called "Save" so that it is never confused with the name's.
 */
export function RetentionSetting({ orgId }: { orgId: string }) {
  const info = useApi(Q.retention(orgId));
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);

  const change = (days: number | null) => {
    setError(null);
    start(async () => {
      const result = await changes.setRetention(orgId, days);
      if (!result.ok) return setError(result.error);
      toast.success(
        days === null ? "Using the default retention" : "Retention updated",
      );
    });
  };

  return (
    <Form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const typed = String(new FormData(event.currentTarget).get("days"));
        const parsed = parseDays(typed, info);
        if (!parsed.ok) return setError(parsed.error);
        change(parsed.days);
      }}
    >
      <div className="flex flex-wrap items-start gap-2">
        <Field
          id="org-retention"
          label="Keep sessions for"
          hint={`Whole days, from ${info.min} to ${info.max}.`}
          error={error}
        >
          {(control) => (
            <span className="flex items-center gap-2">
              <Input
                {...control}
                key={info.retentionDays}
                name="days"
                type="number"
                inputMode="numeric"
                min={info.min}
                max={info.max}
                step={1}
                defaultValue={info.retentionDays}
                disabled={pending}
                className="w-24"
              />
              <span className="text-body text-muted-foreground">days</span>
            </span>
          )}
        </Field>
        <Button type="submit" disabled={pending} className="mt-6">
          {pending ? "Updating…" : "Update retention"}
        </Button>
        {info.custom && (
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={() => change(null)}
            className="mt-6"
          >
            Use the default ({plural(info.default, "day")})
          </Button>
        )}
      </div>
      <p className="text-caption text-muted-foreground">
        {info.custom
          ? `This organisation's own setting. The default is ${plural(info.default, "day")}.`
          : "The default for every organisation."}{" "}
        Shortening it deletes the sessions that are now older than that within a
        day.
      </p>
    </Form>
  );
}

/**
 * The owner's way out: what deleting does, how long it can be undone, how to undo it, and a dialog that asks for
 * the organisation's slug before it goes ahead. Only owners see it, and the API refuses anyone else.
 */
export function DeleteOrg({
  orgId,
  name,
  slug,
}: {
  orgId: string;
  name: string;
  slug: string;
}) {
  const { deletionGraceDays } = useApi(Q.retention(orgId));
  const grace = plural(deletionGraceDays, "day");
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const ready = typed === slug;

  return (
    <div className="space-y-4">
      <div className="max-w-3xl space-y-2 text-body">
        <p>
          Hides the organisation from everyone at once and erases it for good
          after {grace}: its projects, SDK keys, members, integrations,
          sessions, recordings and audit log. Tickets already created in Linear
          or GitHub stay where they are.
        </p>
        <p className="text-muted-foreground">
          Changed your mind? Contact support within the {grace}, give them this
          organisation&apos;s ID, <code className="sb-code">{orgId}</code>, and
          ask for it to be restored. After that it cannot be recovered.
        </p>
      </div>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) {
            setTyped("");
            setError(null);
          }
        }}
      >
        <DialogTrigger render={<Button variant="destructive-outline" />}>
          Delete organisation…
        </DialogTrigger>
        <DialogContent showCloseButton={false}>
          <Form
            noValidate
            className="grid gap-5"
            onSubmit={(event) => {
              event.preventDefault();
              if (!ready) return;
              setError(null);
              start(async () => {
                const result = await deleteOrg(orgId, typed);
                if (result && !result.ok) return setError(result.error);
                // Deleted (the action redirects, so there is no answer): the organisations it remembers are out of date.
                clearQueries();
              });
            }}
          >
            <DialogHeader>
              <DialogTitle>Delete {name}?</DialogTitle>
              <DialogDescription>
                Nobody will be able to open it, and the widget stops recording
                on its sites. In {grace} everything in it is erased for good.
                Until then support can restore it: give them the ID{" "}
                <code className="sb-code">{orgId}</code>.
              </DialogDescription>
            </DialogHeader>
            <Field
              id="delete-org-confirm"
              label={
                <>
                  Type <code className="sb-code">{slug}</code> to confirm
                </>
              }
              error={error}
            >
              {(control) => (
                <Input
                  {...control}
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  disabled={pending}
                />
              )}
            </Field>
            <DialogFooter>
              <DialogClose render={<Button type="button" variant="outline" />}>
                Cancel
              </DialogClose>
              <Button
                type="submit"
                variant="destructive"
                disabled={!ready || pending}
              >
                {pending ? "Deleting…" : "Delete organisation"}
              </Button>
            </DialogFooter>
          </Form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
