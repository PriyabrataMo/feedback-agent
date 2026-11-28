"use client";

import { snippets, type SnippetTab as Tab } from "@/lib/snippets";
import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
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
import { changes } from "@/lib/query/changes";
import { FormError, Lozenge } from "./bits";
import { ConfirmButton, run, textareaClass } from "./confirm";
import { CodeBlock, CopyButton } from "./copy";
import { LocalTime } from "./local-time";
import { time, useSort } from "./sort";
import { Form } from "./until-hydrated";

const parseOrigins = (value: string) =>
  value
    .split(/[\s,]+/)
    .map((origin) => origin.trim().replace(/\/+$/, ""))
    .filter(Boolean);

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
  const [error, setError] = useState<string | null>(null);

  function submit(form: FormData) {
    setError(null);
    start(async () => {
      const result = await changes.createProject(
        orgId,
        String(form.get("name") ?? "").trim(),
        parseOrigins(String(form.get("origins") ?? "")),
      );
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setOpen(false);
      router.push(`/dashboard/${orgId}/projects/${result.data.id}`);
    });
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger
        render={<Button variant={primary ? "default" : "outline"} />}
      >
        <Plus aria-hidden="true" />
        New project
      </DialogTrigger>
      <DialogContent>
        <form action={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>New project</DialogTitle>
            <DialogDescription>
              One project per product you embed Showbug in. It gets its own key,
              allowed origins and limits.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="project-name">Name</Label>
            <Input
              id="project-name"
              name="name"
              required
              maxLength={80}
              placeholder="Acme web app"
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="project-origins">Allowed origins</Label>
            <textarea
              id="project-origins"
              name="origins"
              required
              className={textareaClass}
              placeholder={"https://app.example.com\nhttp://localhost:3000"}
              aria-describedby="project-origins-hint"
            />
            <p
              id="project-origins-hint"
              className="text-sm text-muted-foreground"
            >
              One per line. The widget only works on pages served from these
              origins. You can change them later.
            </p>
          </div>
          <FormError message={error} />
          <DialogFooter>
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

  function save(form: FormData) {
    const limits = Object.fromEntries(
      LIMIT_FIELDS.map(({ key }) => [key, Number(form.get(key))]),
    ) as Limits;
    start(async () => {
      await run(
        () =>
          changes.updateProject(orgId, project.id, {
            name: String(form.get("name") ?? "").trim(),
            allowedOrigins: parseOrigins(String(form.get("origins") ?? "")),
            limits,
          }),
        "Project saved",
      );
    });
  }

  return (
    <Form action={save} className="space-y-5">
      <fieldset disabled={!canEdit || pending} className="space-y-5">
        <div className="space-y-1.5">
          <Label htmlFor="settings-name">Name</Label>
          <Input
            id="settings-name"
            name="name"
            required
            maxLength={80}
            defaultValue={project.name}
            className="max-w-md"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="settings-origins">Allowed origins</Label>
          <textarea
            id="settings-origins"
            name="origins"
            required
            className={`${textareaClass} max-w-md`}
            defaultValue={project.allowedOrigins.join("\n")}
            aria-describedby="settings-origins-hint"
          />
          <p
            id="settings-origins-hint"
            className="text-sm text-muted-foreground"
          >
            One per line, scheme and host only (https://app.example.com). A
            request from any other origin is refused.
          </p>
        </div>
        <div className="grid max-w-2xl gap-4 sm:grid-cols-2">
          {LIMIT_FIELDS.map(({ key, label, hint, min, max }) => (
            <div key={key} className="space-y-1.5">
              <Label htmlFor={`limit-${key}`}>{label}</Label>
              <Input
                id={`limit-${key}`}
                name={key}
                type="number"
                inputMode="numeric"
                required
                min={min}
                max={max}
                defaultValue={project.limits[key]}
                aria-describedby={`limit-${key}-hint`}
              />
              <p
                id={`limit-${key}-hint`}
                className="text-sm text-muted-foreground"
              >
                {hint}
              </p>
            </div>
          ))}
        </div>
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
                  <LocalTime iso={key.lastUsedAt} />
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
            className={`-mb-px border-b-2 px-1 pb-2 text-[0.9375rem] font-semibold outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring ${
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
      </div>
    </div>
  );
}
