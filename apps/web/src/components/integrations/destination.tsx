"use client";

import { useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { Lozenge } from "@/components/app/bits";
import { ConfirmButton, selectClass } from "@/components/app/confirm";
import { LocalTime } from "@/components/app/local-time";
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
import { Field } from "@/components/app/field";
import { friendlyError, lastErrorIsCurrent } from "@/lib/delivery-text";
import { changes, reloadIntegrations } from "@/lib/query/changes";
import { EVENT_LABEL, SecretOnce } from "./connect";
import {
  TargetPicker,
  hasTarget,
  sameTarget,
  targetBody,
  type Target,
} from "./target-picker";
import { TestLine } from "./test-result";
import { AUTH_LABEL, KIND_LABEL, type Destination } from "./types";

type Ids = { orgId: string; projectId: string };

const STATUS: Record<
  Destination["status"],
  ["green" | "yellow" | "red" | "neutral", string]
> = {
  active: ["green", "Active"],
  setup: ["yellow", "Needs setup"],
  paused: ["neutral", "Paused"],
  error: ["red", "Reconnect"],
};

function TrackerSettings({
  ids,
  dest,
  canEdit,
}: {
  ids: Ids;
  dest: Destination;
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const kind = dest.kind as "linear" | "github";
  const connection = dest.connection;
  const stored: Target = {
    team: dest.config.team_id ?? "",
    teamName: dest.config.team_name ?? "",
    repo: dest.config.repo ?? "",
    repoId: dest.config.repo_id ?? null,
    labels:
      (kind === "linear" ? dest.config.label_ids : dest.config.labels) ?? [],
    project: dest.config.linear_project_id ?? "",
  };
  // Unchanged, the form shows what is stored, so a save (or anyone else's) shows as soon as the refetch lands.
  const [draft, setDraft] = useState<Target | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (!saved) return;
    const timer = setTimeout(() => setSaved(false), 4000);
    return () => clearTimeout(timer);
  }, [saved]);
  const target = draft ?? stored;
  const dirty = draft !== null && !sameTarget(kind, draft, stored);
  if (!connection) {
    return (
      <p className="text-sm text-muted-foreground">
        This destination is not connected to an account. Remove it and add it
        again.
      </p>
    );
  }
  return (
    <div className="space-y-3">
      <TargetPicker
        idPrefix={dest.id}
        orgId={ids.orgId}
        connectionId={connection.id}
        kind={kind}
        value={target}
        onChange={(next) => {
          setDraft(next);
          setSaved(false);
        }}
        disabled={!canEdit || pending}
      />
      {canEdit && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            disabled={pending || !dirty || !hasTarget(kind, target)}
            onClick={() =>
              start(async () => {
                const result = await changes.updateDestination(
                  ids.orgId,
                  ids.projectId,
                  dest.id,
                  targetBody(kind, target),
                );
                if (!result.ok) return void toast.error(result.error);
                // The change has been refetched by now: the form goes back to showing what is stored.
                setDraft(null);
                setSaved(true);
                toast.success("Saved");
              })
            }
          >
            {pending ? "Saving…" : "Save"}
          </Button>
          {saved && (
            <span role="status" className="text-sm text-muted-foreground">
              Saved
            </span>
          )}
          <TestIssueButton ids={ids} dest={dest} disabled={dirty} />
        </div>
      )}
    </div>
  );
}

/** Which events this webhook is sent. Changes apply to the reports that finish after it. */
function EditEvents({ ids, dest }: { ids: Ids; dest: Destination }) {
  const [open, setOpen] = useState(false);
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setError(null);
      }}
    >
      <DialogTrigger render={<Button size="sm" variant="ghost" />}>
        Change events
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Events this webhook is sent</DialogTitle>
          <DialogDescription>
            Reports that finish from now on are sent for the events you tick.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            const events = new FormData(event.currentTarget)
              .getAll("events")
              .map(String);
            setError(null);
            start(async () => {
              const result = await changes.updateDestination(
                ids.orgId,
                ids.projectId,
                dest.id,
                { events },
              );
              if (!result.ok) return setError(result.error);
              toast.success("Saved");
              setOpen(false);
            });
          }}
        >
          <fieldset className="space-y-2">
            <legend className="sr-only">Events</legend>
            {Object.entries(EVENT_LABEL).map(([event, label]) => (
              <label key={event} className="flex items-center gap-2 text-body">
                <input
                  type="checkbox"
                  name="events"
                  value={event}
                  defaultChecked={(dest.config.events ?? []).includes(event)}
                />
                {label}
                <code className="sb-code text-muted-foreground">{event}</code>
              </label>
            ))}
          </fieldset>
          {error && (
            <p role="alert" className="text-sm font-medium text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={pending}>
              {pending ? "Saving…" : "Save events"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const MIN_SEVERITY = [
  ["any", "Every report"],
  ["high", "Only high and critical reports"],
] as const;

/** Which reports this Slack channel gets, and a new webhook URL when Slack issued one. The URL is never shown. */
function SlackSettings({
  ids,
  dest,
  canEdit,
}: {
  ids: Ids;
  dest: Destination;
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const [urlError, setUrlError] = useState<string | null>(null);
  const save = (body: Record<string, unknown>, done: string) =>
    start(async () => {
      setUrlError(null);
      const result = await changes.updateDestination(
        ids.orgId,
        ids.projectId,
        dest.id,
        body,
      );
      if (result.ok) toast.success(done);
      else if ("url" in body) setUrlError(result.error);
      else toast.error(result.error);
    });
  return (
    <div className="flex flex-wrap items-start gap-4">
      <div className="flex min-w-56 flex-col gap-1">
        <label htmlFor={`${dest.id}-min`} className="text-sm font-medium">
          Post
        </label>
        <select
          id={`${dest.id}-min`}
          className={selectClass}
          defaultValue={dest.config.min_severity ?? "any"}
          disabled={!canEdit || pending}
          onChange={(event) =>
            save({ minSeverity: event.target.value }, "Saved")
          }
        >
          {MIN_SEVERITY.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </div>
      {canEdit && (
        <form
          className="flex min-w-64 flex-1 flex-wrap items-start gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const form = event.currentTarget;
            const url = String(new FormData(form).get("url") ?? "").trim();
            save({ url }, "Webhook URL replaced");
            form.reset();
          }}
        >
          <Field
            id={`${dest.id}-slack-url`}
            label="Replace the webhook URL"
            error={urlError}
            className="min-w-64 flex-1"
          >
            {(control) => (
              <Input
                {...control}
                name="url"
                type="url"
                autoComplete="off"
                placeholder="https://hooks.slack.com/services/…"
                disabled={pending}
                required
              />
            )}
          </Field>
          <Button
            type="submit"
            size="sm"
            variant="outline"
            disabled={pending}
            className="mt-6"
          >
            Replace
          </Button>
        </form>
      )}
    </div>
  );
}

function WebhookSettings({
  ids,
  dest,
  canEdit,
}: {
  ids: Ids;
  dest: Destination;
  canEdit: boolean;
}) {
  const [pending, start] = useTransition();
  const [secret, setSecret] = useState<string | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);
  return (
    <div className="space-y-3">
      <form
        className="flex flex-wrap items-start gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          const url = String(
            new FormData(event.currentTarget).get("url") ?? "",
          ).trim();
          setUrlError(null);
          start(async () => {
            const result = await changes.updateDestination(
              ids.orgId,
              ids.projectId,
              dest.id,
              { url },
            );
            if (result.ok) toast.success("Saved");
            else setUrlError(result.error);
          });
        }}
      >
        <Field
          id={`${dest.id}-url`}
          label="Endpoint URL"
          error={urlError}
          className="min-w-64 flex-1"
        >
          {(control) => (
            <Input
              {...control}
              name="url"
              type="url"
              defaultValue={dest.config.url}
              disabled={!canEdit || pending}
              required
            />
          )}
        </Field>
        {canEdit && (
          <Button
            type="submit"
            size="sm"
            variant="outline"
            disabled={pending}
            className="mt-6"
          >
            Save URL
          </Button>
        )}
        {canEdit && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={pending}
            className="mt-6"
            onClick={() =>
              start(async () => {
                const result = await changes.rotateSecret(
                  ids.orgId,
                  ids.projectId,
                  dest.id,
                );
                if (result.ok) setSecret(result.data.secret);
                else toast.error(result.error);
              })
            }
          >
            Rotate secret
          </Button>
        )}
      </form>
      <p className="text-sm text-muted-foreground">
        Events: {(dest.config.events ?? []).join(", ")}
        {canEdit && <EditEvents ids={ids} dest={dest} />}
        {dest.previousSecretUntil && (
          <>
            {" "}
            · The previous secret still signs until{" "}
            <LocalTime iso={dest.previousSecretUntil} />
          </>
        )}
      </p>
      <Dialog
        open={secret !== null}
        onOpenChange={(open) => {
          if (!open) {
            setSecret(null);
            void reloadIntegrations(ids.orgId, ids.projectId);
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New signing secret</DialogTitle>
            <DialogDescription>
              The old secret keeps working for 24 hours, so you can switch your
              receiver over.
            </DialogDescription>
          </DialogHeader>
          {secret && (
            <SecretOnce
              secret={secret}
              onDone={() => {
                setSecret(null);
                void reloadIntegrations(ids.orgId, ids.projectId);
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

type TestIssue = {
  ok: boolean;
  error: string | null;
  externalId: string | null;
  url: string | null;
  closed: boolean;
  closeError: string | null;
};

/** What "Send test issue" did, with a link to the issue it opened. */
function TestIssueLine({ kind, result }: { kind: string; result: TestIssue }) {
  if (!result.ok)
    return (
      <span className="text-destructive">
        Test issue not created: {friendlyError(result.error) || "no answer"}
      </span>
    );
  const issue = result.url ? (
    <a
      href={result.url}
      target="_blank"
      rel="noreferrer"
      className="font-medium text-primary underline-offset-2 hover:underline"
    >
      {result.externalId}
    </a>
  ) : (
    <span className="font-medium text-foreground">{result.externalId}</span>
  );
  return result.closed ? (
    <>
      Test issue {issue} created and {kind === "linear" ? "archived" : "closed"}
      .
    </>
  ) : (
    <>
      Test issue {issue} created, but not closed:{" "}
      {friendlyError(result.closeError)}
    </>
  );
}

/** Opens a real issue with the destination's labels and closes it again: what a report will do, end to end. */
function TestIssueButton({
  ids,
  dest,
  disabled,
}: {
  ids: Ids;
  dest: Destination;
  disabled: boolean;
}) {
  const [pending, start] = useTransition();
  const [result, setResult] = useState<TestIssue | null>(null);
  if (dest.status === "setup") return null;
  return (
    <>
      <Button
        size="sm"
        variant="outline"
        disabled={pending || disabled}
        title={disabled ? "Save first: the test uses the saved settings" : ""}
        onClick={() =>
          start(async () => {
            const answer = await changes.sendTestIssue(
              ids.orgId,
              ids.projectId,
              dest.id,
            );
            if (!answer.ok) return void toast.error(answer.error);
            setResult(answer.data);
          })
        }
      >
        {pending ? "Sending…" : "Send test issue"}
      </Button>
      <span role="status" className="text-sm text-muted-foreground">
        {result && <TestIssueLine kind={dest.kind} result={result} />}
      </span>
    </>
  );
}

function TestButton({ ids, dest }: { ids: Ids; dest: Destination }) {
  const [pending, start] = useTransition();
  const tracker = dest.kind === "linear" || dest.kind === "github";
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await changes.testDestination(
            ids.orgId,
            ids.projectId,
            dest.id,
          );
          if (!result.ok) toast.error(result.error);
          else if (result.data.ok)
            toast.success(
              tracker
                ? "Access checked"
                : `Test passed${result.data.code ? ` (HTTP ${result.data.code})` : ""} in ${result.data.latencyMs} ms`,
            );
          else
            toast.error(
              `${tracker ? "Check failed" : "Test failed"}: ${result.data.error ?? "no answer"}`,
            );
        })
      }
    >
      {pending
        ? tracker
          ? "Checking…"
          : "Testing…"
        : tracker
          ? "Check access"
          : dest.kind === "slack"
            ? "Send test message"
            : "Send test event"}
    </Button>
  );
}

function PauseButton({ ids, dest }: { ids: Ids; dest: Destination }) {
  const [pending, start] = useTransition();
  if (dest.status !== "active" && dest.status !== "paused") return null;
  const next = dest.status === "active" ? "paused" : "active";
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await changes.updateDestination(
            ids.orgId,
            ids.projectId,
            dest.id,
            {
              status: next,
            },
          );
          if (!result.ok) toast.error(result.error);
          else toast.success(next === "paused" ? "Paused" : "Resumed");
        })
      }
    >
      {next === "paused" ? "Pause" : "Resume"}
    </Button>
  );
}

export function DestinationCard({
  ids,
  dest,
  canEdit,
}: {
  ids: Ids;
  dest: Destination;
  canEdit: boolean;
}) {
  const [tone, label] = STATUS[dest.status];
  const health = dest.health;
  const connection = dest.connection;
  const settings = `/dashboard/${ids.orgId}/settings/integrations`;
  return (
    <div
      data-destination={dest.kind}
      className="space-y-4 rounded-card border border-border p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold">{KIND_LABEL[dest.kind]}</h3>
            <Lozenge tone={tone}>{label}</Lozenge>
            {health.openUntil && new Date(health.openUntil) > new Date() && (
              <Lozenge tone="red">Backing off</Lozenge>
            )}
          </div>
          <p className="text-sm text-muted-foreground">
            {connection ? "Sends through " : "Connected as "}
            <span className="font-medium text-foreground">
              {dest.account.name || "—"}
            </span>{" "}
            ·{" "}
            {dest.kind === "slack" ? "Incoming webhook" : AUTH_LABEL[dest.auth]}
            {connection && (
              <>
                {" "}
                ·{" "}
                <Link
                  href={settings}
                  className="font-medium text-primary underline-offset-2 hover:underline"
                >
                  Manage connection
                </Link>
              </>
            )}{" "}
            · Last success <LocalTime iso={health.lastOkAt} />
          </p>
          {dest.status === "paused" && (
            <p className="text-sm text-muted-foreground">
              Paused: new reports are held and sent when you resume.
            </p>
          )}
          {dest.status === "error" && connection && (
            <p className="text-sm text-destructive">
              The {connection.kind === "linear" ? "Linear" : "GitHub"}{" "}
              connection needs attention
              {connection.health.lastError
                ? `: ${friendlyError(connection.health.lastError)}`
                : "."}{" "}
              <Link
                href={settings}
                className="font-medium underline underline-offset-2"
              >
                Open Integrations settings
              </Link>
            </p>
          )}
          {lastErrorIsCurrent(health) && (
            <p
              className="text-sm text-destructive"
              title={health.lastError ?? ""}
            >
              Last error <LocalTime iso={health.lastErrorAt} />:{" "}
              {friendlyError(health.lastError)}
            </p>
          )}
          {dest.status !== "setup" && (
            <TestLine test={health.lastTest} kind={dest.kind} />
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {canEdit && dest.status !== "setup" && (
            <TestButton ids={ids} dest={dest} />
          )}
          {canEdit && <PauseButton ids={ids} dest={dest} />}
          {canEdit && (
            <ConfirmButton
              label="Remove"
              variant="destructive-outline"
              title={`Remove this ${KIND_LABEL[dest.kind]} integration?`}
              body={
                connection
                  ? "Reports stop going to it and pending deliveries are cancelled. Issues already created stay where they are. The connection stays in Settings → Integrations, for your other projects."
                  : "Pending deliveries to it are cancelled."
              }
              confirm="Remove"
              done="Removed"
              action={() =>
                changes.removeDestination(ids.orgId, ids.projectId, dest.id)
              }
            />
          )}
        </div>
      </div>
      {dest.kind === "webhook" ? (
        // Its fields start from what is stored: a change (anyone's) starts them again.
        <WebhookSettings
          key={dest.updatedAt ?? ""}
          ids={ids}
          dest={dest}
          canEdit={canEdit}
        />
      ) : dest.kind === "slack" ? (
        <SlackSettings
          key={dest.updatedAt ?? ""}
          ids={ids}
          dest={dest}
          canEdit={canEdit}
        />
      ) : (
        <TrackerSettings ids={ids} dest={dest} canEdit={canEdit} />
      )}
    </div>
  );
}
