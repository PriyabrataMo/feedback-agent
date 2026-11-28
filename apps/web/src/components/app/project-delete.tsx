"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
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
import type { Project } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { plural } from "@/lib/retention";
import { Field } from "./field";
import { Form } from "./until-hydrated";

const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { dateStyle: "long" });

/**
 * The owner's way to remove a project: what deleting does, how long it can be undone, how to undo it, and a dialog
 * that asks for the project's slug before it goes ahead. Only owners see it, and the API refuses anyone else. The
 * grace period is the organisation's (the API says how long), so no screen states a number of its own.
 */
export function DeleteProject({
  orgId,
  project,
}: {
  orgId: string;
  project: Project;
}) {
  const { deletionGraceDays } = useApi(Q.retention(orgId));
  const grace = plural(deletionGraceDays, "day");
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const ready = typed === project.slug;

  return (
    <div className="space-y-4">
      <div className="max-w-3xl space-y-2 text-body">
        <p>
          Hides the project from everyone at once and erases it for good after{" "}
          {grace}: its keys, sessions, recordings, integrations and delivery
          log. The widget stops accepting reports on every site that uses its
          keys. Tickets already created in Linear or GitHub stay where they are.
        </p>
        <p className="text-muted-foreground">
          Changed your mind? Contact support within the {grace}, give them this
          project&apos;s ID, <code className="sb-code">{project.id}</code>, and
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
          Delete project…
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
                const result = await changes.deleteProject(
                  orgId,
                  project.id,
                  typed,
                );
                if (!result.ok) return setError(result.error);
                setOpen(false);
                toast.success("Project scheduled for deletion", {
                  description: `${project.name} is hidden now and will be erased for good on ${day(result.data.purgeAfter)}. Contact support before then to restore it.`,
                });
                router.push(`/dashboard/${orgId}`); // the project list
              });
            }}
          >
            <DialogHeader>
              <DialogTitle>Delete {project.name}?</DialogTitle>
              <DialogDescription>
                Nobody will be able to open it, and the widget stops recording
                on its sites. In {grace} everything in it is erased for good.
                Until then support can restore it: give them the ID{" "}
                <code className="sb-code">{project.id}</code>.
              </DialogDescription>
            </DialogHeader>
            <Field
              id="delete-project-confirm"
              label={
                <>
                  Type <code className="sb-code">{project.slug}</code> to
                  confirm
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
                {pending ? "Deleting…" : "Delete project"}
              </Button>
            </DialogFooter>
          </Form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
