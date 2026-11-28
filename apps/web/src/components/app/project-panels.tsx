"use client";

import { snippets, type SnippetTab as Tab } from "@/lib/snippets";
import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";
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
import { Form } from "./until-hydrated";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Limits, Project, ProjectKey } from "@/lib/platform";
import { normalizeOrigins } from "@/lib/origins";
import { changes } from "@/lib/query/changes";
import { FormError, Lozenge } from "./bits";
import { ConfirmButton, run, textareaClass } from "./confirm";
import { CodeBlock, CopyButton } from "./copy";
import { Field } from "./field";
import { InstallHint } from "./install-hints";
import { LocalTime } from "./local-time";
import { RelativeTime } from "./relative-time";
import { time, useSort } from "./sort";

type Failure = { code?: string; message: string };
const failure = (result: { error: string; code?: string }): Failure => ({
  code: result.code,
  message: result.error,
});

export function NewProjectDialog({
  orgId,
  primary = false,
}: {
  orgId: string;
  primary?: boolean;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [pending, start] = useTransition();
  const [error, setError] = useState<Failure | null>(null);
  // Each failure goes under the field it is about; the rest stays at the foot of the form.
  const originsError = error?.code === "invalid_origins" ? error.message : null;
  const nameError = error?.code === "slug_taken" ? error.message : null;

  // onSubmit, not a form action: React empties a form once its action finishes, failed or not.
  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const { origins, notes } = normalizeOrigins(
      String(form.get("origins") ?? ""),
    );
    setError(null);
    start(async () => {
      const result = await changes.createProject(
        orgId,
        String(form.get("name") ?? "").trim(),
        origins,
      );
      if (!result.ok) return setError(failure(result));
      setOpen(false);
      toast.success("Project created", {
        description: notes.join(" ") || undefined,
      });
      router.push(`/dashboard/${orgId}/projects/${result.data.id}`);
    });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setError(null);
      }}
    >
      <DialogTrigger
        render={<Button variant={primary ? "default" : "outline"} />}
      >
        <Plus aria-hidden="true" />
        New project
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>New project</DialogTitle>
            <DialogDescription>
              One project per product you embed Showbug in. It gets its own key,
              allowed origins and limits.
            </DialogDescription>
          </DialogHeader>
          <Field id="project-name" label="Name" error={nameError}>
            {(control) => (
              <Input
                {...control}
                name="name"
                required
                maxLength={80}
                placeholder="Acme web app"
              />
            )}
          </Field>
          <Field
            id="project-origins"
            label="Allowed origins"
            error={originsError}
            hint="One per line. The widget only works on pages served from these origins. A path is removed and a missing http(s):// is added. You can change them later."
          >
            {(control) => (
              <textarea
                {...control}
                name="origins"
                required
                className={textareaClass}
                placeholder={"https://app.example.com\nhttp://localhost:3000"}
              />
            )}
          </Field>
          <FormError
            message={originsError || nameError ? null : error?.message}
          />
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={pending}>
              {pending ? "Creating…" : "Create project"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const LIMIT_FIELDS: {
  key: keyof Limits;
  label: string;
  hint: string;
  min: number;
  max: number;
}[] = [
  {
    key: "max_session_seconds",
    label: "Longest report (seconds)",
    hint: "30 to 600",
    min: 30,
    max: 600,
  },
  {
    key: "max_sessions_per_hour",
    label: "Reports per hour",
    hint: "0 to 300",
    min: 0,
    max: 300,
  },
  {
    key: "max_sessions_per_month",
    label: "Reports per month",
    hint: "0 to 10,000",
    min: 0,
    max: 10000,
  },
  {
    key: "max_sessions_per_ip_hour",
    label: "Reports per visitor IP per hour",
    hint: "0 to 60",
    min: 0,
    max: 60,
  },
];

export function ProjectSettings({
  orgId,
  project,
  canEdit,
}: {
  orgId: string;
  project: Project;
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<Failure | null>(null);
  const originsError = error?.code === "invalid_origins" ? error.message : null;
  const limitsError = error?.code === "invalid_limits" ? error.message : null;
  const nameError = error?.code === "slug_taken" ? error.message : null;

  function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const limits = Object.fromEntries(
      LIMIT_FIELDS.map(({ key }) => [key, Number(form.get(key))]),
    ) as Limits;
    const { origins, notes } = normalizeOrigins(
      String(form.get("origins") ?? ""),
    );
    setError(null);
    start(async () => {
      const result = await changes.updateProject(orgId, project.id, {
        name: String(form.get("name") ?? "").trim(),
        allowedOrigins: origins,
        limits,
      });
      if (!result.ok) return setError(failure(result));
      toast.success("Project saved", {
        description: notes.join(" ") || undefined,
      });
    });
  }

  return (
    <Form onSubmit={save} className="space-y-5">
      <fieldset disabled={!canEdit || pending} className="space-y-5">
        <Field
          id="settings-name"
          label="Name"
          error={nameError}
          className="max-w-md"
        >
          {(control) => (
            <Input
              {...control}
              name="name"
              required
              maxLength={80}
              defaultValue={project.name}
            />
          )}
        </Field>
        <Field
          id="settings-origins"
          label="Allowed origins"
          error={originsError}
          className="max-w-md"
          hint="One per line, scheme and host only (https://app.example.com). A path is removed and a missing http(s):// is added. A request from any other origin is refused."
        >
          {(control) => (
            <textarea
              {...control}
              name="origins"
              required
              className={`${textareaClass} max-w-md`}
              defaultValue={project.allowedOrigins.join("\n")}
            />
          )}
        </Field>
        <div className="grid max-w-2xl gap-4 sm:grid-cols-2">
          {LIMIT_FIELDS.map(({ key, label, hint, min, max }) => (
            <Field key={key} id={`limit-${key}`} label={label} hint={hint}>
              {(control) => (
                <Input
                  {...control}
                  name={key}
                  type="number"
                  inputMode="numeric"
                  required
                  min={min}
                  max={max}
                  defaultValue={project.limits[key]}
                  aria-invalid={limitsError ? true : undefined}
                />
              )}
            </Field>
          ))}
        </div>
        <FormError
          message={
            limitsError || (originsError || nameError ? null : error?.message)
          }
        />
      </fieldset>
      {canEdit ? (
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : "Save changes"}
        </Button>
      ) : (
        <p className="text-sm text-muted-foreground">
          Only admins and owners can change project settings.
        </p>
      )}
    </Form>
  );
}

export function PauseProject({
  orgId,
  project,
}: {
  orgId: string;
  project: Project;
}) {
  const [pending, start] = useTransition();
  if (project.status === "active") {
    return (
      <ConfirmButton
        variant="outline"
        size="default"
        label="Pause project"
        title={`Pause ${project.name}?`}
        body="The widget stops accepting new reports on every site that uses this project's keys. Recorded sessions stay. You can resume at any time."
        confirm="Pause project"
        done="Project paused"
        action={() =>
          changes.updateProject(orgId, project.id, { status: "suspended" })
        }
      />
    );
  }
  return (
    <Button
      disabled={pending}
      onClick={() =>
        start(async () => {
          await run(
            () =>
              changes.updateProject(orgId, project.id, { status: "active" }),
            "Project resumed",
          );
        })
      }
    >
      {pending ? "Resuming…" : "Resume project"}
    </Button>
  );
}

export function KeysPanel({
  orgId,
  projectId,
  keys,
  canEdit,
}: {
  orgId: string;
  projectId: string;
  keys: ProjectKey[];
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const [label, setLabel] = useState("");
  const { sorted, head } = useSort(
    keys,
    {
      key: (k) => k.publicKey,
      label: (k) => k.label ?? "",
      status: (k) => k.status,
      created: (k) => time(k.createdAt),
      used: (k) => time(k.lastUsedAt),
    },
    { key: "created", desc: true },
  );

  return (
    <div>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              {head("key", "Key", "pl-5")}
              {head("label", "Label")}
              {head("status", "Status")}
              {head("created", "Created")}
              {head("used", "Last used")}
              <TableHead className="pr-5">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sorted.map((key) => (
              <TableRow key={key.id}>
                <TableCell className="pl-5">
                  <span className="flex items-center gap-2">
                    <code className="sb-code">{key.publicKey}</code>
                    {key.status === "active" && (
                      <CopyButton value={key.publicKey} label="Copy" />
                    )}
                  </span>
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {key.label ?? "—"}
                </TableCell>
                <TableCell>
                  {key.status === "active" ? (
                    <Lozenge tone="green">Active</Lozenge>
                  ) : (
                    <Lozenge tone="red">Revoked</Lozenge>
                  )}
                </TableCell>
                <TableCell>
                  <LocalTime iso={key.createdAt} dateOnly />
                </TableCell>
                <TableCell>
                  <RelativeTime iso={key.lastUsedAt} />
                </TableCell>
                <TableCell className="pr-5 text-right">
                  {canEdit && key.status === "active" && (
                    <ConfirmButton
                      label="Revoke"
                      title="Revoke this key?"
                      body="Every site still using it stops being able to send reports within about 30 seconds. This cannot be undone; you would create a new key."
                      confirm="Revoke key"
                      done="Key revoked"
                      action={() => changes.revokeKey(orgId, projectId, key.id)}
                    />
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {canEdit && (
        <Form
          className="flex flex-wrap items-end gap-2 border-t border-border px-5 py-4"
          action={() =>
            start(async () => {
              const result = await run(
                () => changes.createKey(orgId, projectId, label.trim()),
                "Key created",
              );
              if (result?.ok) setLabel("");
            })
          }
        >
          <div className="space-y-1.5">
            <Label htmlFor="key-label">New key label (optional)</Label>
            <Input
              id="key-label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              maxLength={60}
              placeholder="Staging"
              className="w-56"
            />
          </div>
          <Button type="submit" variant="outline" disabled={pending}>
            <Plus aria-hidden="true" />
            {pending ? "Creating…" : "Create key"}
          </Button>
        </Form>
      )}
    </div>
  );
}

const TABS: { id: Tab; label: string }[] = [
  { id: "html", label: "HTML" },
  { id: "next", label: "Next.js" },
  { id: "react", label: "React" },
];

export function InstallSnippets({
  loaderUrl,
  apiUrl,
  publicKey,
}: {
  loaderUrl: string;
  apiUrl: string;
  publicKey: string;
}) {
  const [tab, setTab] = useState<Tab>("html");
  const code = snippets(loaderUrl, apiUrl, publicKey);
  return (
    <div className="space-y-3">
      <div
        role="tablist"
        aria-label="Framework"
        className="flex gap-4 border-b border-border"
      >
        {TABS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="tab"
            id={`snippet-tab-${id}`}
            aria-selected={tab === id}
            aria-controls="snippet-panel"
            onClick={() => setTab(id)}
            className={`-mb-px border-b-2 px-1 pb-2 text-body font-semibold outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring ${
              tab === id
                ? "border-primary text-primary"
                : "border-transparent text-muted-foreground hover:border-input/50 hover:text-foreground"
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <div
        id="snippet-panel"
        role="tabpanel"
        aria-labelledby={`snippet-tab-${tab}`}
      >
        <CodeBlock code={code[tab]} />
        <div className="mt-3 space-y-1.5 text-body text-muted-foreground">
          <p>
            <strong className="font-semibold text-foreground">Where: </strong>
            <InstallHint tab={tab} part="where" />
          </p>
          <p>
            <strong className="font-semibold text-foreground">
              Check it:{" "}
            </strong>
            <InstallHint tab={tab} part="confirm" />
          </p>
        </div>
      </div>
    </div>
  );
}
