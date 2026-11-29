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
import {
  SUPPORT_EMAIL,
  describeRetention,
  lowers,
  loweringWarning,
  plural,
} from "@/lib/retention";
import { selectClass } from "./confirm";
import { Field } from "./field";
import { Form } from "./until-hydrated";

/**
 * How long the organisation keeps its sessions. Admins see it; only an owner changes it, to one of the API's choices,
 * and confirms first when that deletes reports sooner. A longer retention than the choices is an operator's, on
 * request: it shows as custom, read-only. The button is not called "Save" so that it is never confused with the name's.
 */
export function RetentionSetting({
  orgId,
  canChange,
}: {
  orgId: string;
  canChange: boolean;
}) {
  const info = useApi(Q.retention(orgId));
  const current = info.retentionDays;
  const [picked, setPicked] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const choice = picked ?? (info.custom ? null : current);

  const change = (days: number) => {
    setError(null);
    start(async () => {
      const result = await changes.setRetention(orgId, days);
      setConfirming(null);
      if (!result.ok) return setError(result.error);
      setPicked(null);
      toast.success("Retention updated");
    });
  };

  const contact = (
    <p className="text-caption text-muted-foreground">
      Need longer?{" "}
      <a
        href={`mailto:${SUPPORT_EMAIL}`}
        className="font-medium text-foreground underline underline-offset-4"
      >
        Contact us
      </a>
    </p>
  );

  if (!canChange) {
    return (
      <div className="space-y-2">
        <p className="text-body">
          Sessions are kept for{" "}
          <strong data-testid="retention-current">
            {describeRetention(info)}
          </strong>
          .
        </p>
        <p className="text-caption text-muted-foreground">
          Only an owner can change it.
        </p>
        {contact}
      </div>
    );
  }

  return (
    <Form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (choice === null || choice === current) return;
        if (lowers(current, choice)) return setConfirming(choice);
        change(choice);
      }}
    >
      {info.custom && (
        <p className="text-body">
          <strong data-testid="retention-current">
            {describeRetention(info)}
          </strong>
          . You can switch back to one of the periods below.
        </p>
      )}
      <div className="flex flex-wrap items-start gap-2">
        <Field
          id="org-retention"
          label="Keep sessions for"
          hint="Up to 90 days on every plan."
          error={error}
        >
          {(control) => (
            <select
              {...control}
              name="days"
              className={`${selectClass} min-w-36`}
              value={choice ?? ""}
              disabled={pending}
              onChange={(event) => {
                setError(null);
                setPicked(Number(event.target.value));
              }}
            >
              {choice === null && (
                <option value="" disabled>
                  Choose a period
                </option>
              )}
              {info.choices.map((days) => (
                <option key={days} value={days}>
                  {plural(days, "day")}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Button
          type="submit"
          disabled={pending || choice === null || choice === current}
          className="mt-6"
        >
          {pending ? "Updating…" : "Update retention"}
        </Button>
      </div>
      {contact}
      <Dialog
        open={confirming !== null}
        onOpenChange={(open) => {
          if (!open && !pending) setConfirming(null);
        }}
      >
        <DialogContent showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>
              Keep sessions for {plural(confirming ?? 0, "day")}?
            </DialogTitle>
            <DialogDescription>
              {loweringWarning(confirming ?? 0)}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose
              render={<Button variant="outline" disabled={pending} />}
            >
              Cancel
            </DialogClose>
            <Button
              variant="destructive"
              disabled={pending}
              onClick={() => confirming !== null && change(confirming)}
            >
              {pending ? "Updating…" : "Lower retention"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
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
