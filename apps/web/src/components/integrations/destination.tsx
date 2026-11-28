"use client";

import { useEffect, useState, useTransition } from "react";
import { toast } from "sonner";
import { loadOptions } from "@/app/dashboard/[orgId]/projects/[projectId]/integrations/actions";
import { Lozenge } from "@/components/app/bits";
import { ConfirmButton, selectClass } from "@/components/app/confirm";
import { LocalTime } from "@/components/app/local-time";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Field } from "@/components/app/field";
import { friendlyError, lastErrorIsCurrent } from "@/lib/delivery-text";
import { changes, reloadIntegrations } from "@/lib/query/changes";
import { SecretOnce } from "./connect";
import { KIND_LABEL, type Destination, type Options } from "./types";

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

const AUTH: Record<Destination["auth"], string> = {
  oauth: "OAuth",
  api_key: "API key",
  app: "GitHub App",
  pat: "Token",
  secret: "Signed",
};

function useOptions(
  ids: Ids,
  dest: Destination,
  query: { team?: string; repo?: string },
) {
  const [options, setOptions] = useState<Options | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = `${query.team ?? ""}|${query.repo ?? ""}`;
  useEffect(() => {
    if (dest.kind === "webhook") return;
    let live = true;
    loadOptions(ids.orgId, ids.projectId, dest.id, query).then((result) => {
      if (!live) return;
      if (result.ok) {
        setOptions(result.data);
        setError(null);
      } else setError(result.error);
    });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids.orgId, ids.projectId, dest.id, dest.kind, key]);
  return { options, error };
}

function Multi({
  id,
  label,
  items,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  items: { id: string; name?: string }[];
  value: string[];
  onChange: (next: string[]) => void;
  disabled: boolean;
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <select
        id={id}
        multiple
        className={`${selectClass} h-28`}
        value={value}
        disabled={disabled || items.length === 0}
        onChange={(e) =>
          onChange(Array.from(e.target.selectedOptions, (o) => o.value))
        }
      >
        {items.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name ?? item.id}
          </option>
        ))}
      </select>
    </div>
  );
}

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
  const linear = dest.kind === "linear";
  const [team, setTeam] = useState(dest.config.team_id ?? "");
  const [repo, setRepo] = useState(dest.config.repo ?? "");
  const [labels, setLabels] = useState<string[]>(
    (linear ? dest.config.label_ids : dest.config.labels) ?? [],
  );
  const [project, setProject] = useState(dest.config.linear_project_id ?? "");
  const { options, error } = useOptions(
    ids,
    dest,
    linear ? { team } : { repo },
  );
  const disabled = !canEdit || pending;

  function save() {
    const patch: Record<string, unknown> = linear
      ? {
          teamId: team,
          teamName: options?.teams?.find((t) => t.id === team)?.name ?? team,
          labelIds: labels,
          linearProjectId: project || null,
        }
      : {
          repo,
          repoId: options?.repos?.find((r) => r.name === repo)?.id ?? null,
          labels,
        };
    start(async () => {
      const result = await changes.updateDestination(
        ids.orgId,
        ids.projectId,
        dest.id,
        patch,
      );
      if (result.ok) toast.success("Saved");
      else toast.error(result.error);
    });
  }

  return (
    <div className="space-y-3">
      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="grid gap-3 md:grid-cols-3">
        <div className="space-y-1.5">
          <Label htmlFor={`${dest.id}-target`}>
            {linear ? "Team" : "Repository"}
          </Label>
          <select
            id={`${dest.id}-target`}
            className={selectClass}
            value={linear ? team : repo}
            disabled={disabled}
            onChange={(e) => {
              setLabels([]);
              if (linear) {
                setTeam(e.target.value);
                setProject("");
              } else setRepo(e.target.value);
            }}
          >
            <option value="">Choose…</option>
            {(linear ? options?.teams : options?.repos)?.map((item) => (
              <option key={item.id} value={linear ? item.id : item.name}>
                {item.name}
              </option>
            ))}
            {!options && (linear ? team : repo) && (
              <option value={linear ? team : repo}>
                {linear ? (dest.config.team_name ?? team) : repo}
              </option>
            )}
          </select>
        </div>
        <Multi
          id={`${dest.id}-labels`}
          label="Labels (optional)"
          items={options?.labels ?? []}
          value={labels}
          onChange={setLabels}
          disabled={disabled}
        />
        {linear && (
          <div className="space-y-1.5">
            <Label htmlFor={`${dest.id}-project`}>
              Linear project (optional)
            </Label>
            <select
              id={`${dest.id}-project`}
              className={selectClass}
              value={project}
              disabled={disabled || !team}
              onChange={(e) => setProject(e.target.value)}
            >
              <option value="">None</option>
              {options?.projects?.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
      {canEdit && (
        <Button
          size="sm"
          disabled={pending || !(linear ? team : repo)}
          onClick={save}
        >
          {pending ? "Saving…" : "Save"}
        </Button>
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
            className="mt-5"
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
            className="mt-5"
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

function TestButton({ ids, dest }: { ids: Ids; dest: Destination }) {
  const [pending, start] = useTransition();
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
              `Test passed${result.data.code ? ` (HTTP ${result.data.code})` : ""} in ${result.data.latencyMs} ms`,
            );
          else toast.error(`Test failed: ${result.data.error ?? "no answer"}`);
        })
      }
    >
      {pending
        ? "Testing…"
        : dest.kind === "webhook"
          ? "Send test event"
          : "Test connection"}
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
  return (
    <div className="space-y-4 rounded-card border border-border p-4">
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
            Connected as{" "}
            <span className="font-medium text-foreground">
              {dest.account.name || "—"}
            </span>{" "}
            · {AUTH[dest.auth]} · Last success{" "}
            <LocalTime iso={health.lastOkAt} />
          </p>
          {lastErrorIsCurrent(health) && (
            <p
              className="text-sm text-destructive"
              title={health.lastError ?? ""}
            >
              Last error <LocalTime iso={health.lastErrorAt} />:{" "}
              {friendlyError(health.lastError)}
            </p>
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
              body="Pending deliveries to it are cancelled. Issues already created stay where they are."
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
        <WebhookSettings ids={ids} dest={dest} canEdit={canEdit} />
      ) : dest.status === "error" ? (
        <p className="text-sm text-muted-foreground">
          This connection no longer works. Remove it and connect again.
        </p>
      ) : (
        <TrackerSettings ids={ids} dest={dest} canEdit={canEdit} />
      )}
    </div>
  );
}
