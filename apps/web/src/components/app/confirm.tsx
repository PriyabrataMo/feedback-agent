"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";
import type { Result } from "@/app/actions";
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

/** Runs a server action and reports its outcome as a toast. Returns whether it succeeded. */
export async function run<T>(
  work: () => Promise<Result<T> | undefined>,
  done?: string,
): Promise<Result<T> | undefined> {
  const result = await work();
  if (result && !result.ok) toast.error(result.error);
  else if (done) toast.success(done);
  return result;
}

/** A button that asks before doing something that cannot be taken back. */
export function ConfirmButton({
  label,
  title,
  body,
  confirm,
  done,
  action,
  variant = "destructive-outline",
  size = "sm",
}: {
  label: React.ReactNode;
  title: string;
  body: React.ReactNode;
  confirm: string;
  done?: string;
  action: () => Promise<Result<unknown> | undefined>;
  variant?: "ghost" | "outline" | "destructive" | "destructive-outline";
  size?: "sm" | "default";
}) {
  const [open, setOpen] = useState(false);
  const [pending, start] = useTransition();
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger render={<Button variant={variant} size={size} />}>
        {label}
      </DialogTrigger>
      <DialogContent showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{body}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>
            Cancel
          </DialogClose>
          <Button
            variant="destructive"
            disabled={pending}
            onClick={() =>
              start(async () => {
                const result = await run(action, done);
                if (!result || result.ok) setOpen(false);
              })
            }
          >
            {pending ? "Working…" : confirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export const selectClass =
  "sb-select h-9 rounded-lg border border-input bg-background px-2.5 text-body outline-none focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50 max-sm:h-11";

export const textareaClass =
  "sb-code min-h-24 w-full rounded-lg border border-input bg-transparent px-2.5 py-2 outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50";
