"use client";

import { useEffect, useState } from "react";
import { loadOptions } from "@/app/dashboard/[orgId]/settings/integrations/actions";
import { selectClass } from "@/components/app/confirm";
import { Label } from "@/components/ui/label";
import type { ConnectionKind, Options } from "./types";
import { fresh } from "@/lib/stale-build";

/** Where in a connection a destination sends: a Linear team (and project), or a GitHub repository, and labels. */
export type Target = {
  team: string;
  teamName: string;
  repo: string;
  repoId: string | null;
  labels: string[];
  project: string;
};

export const NO_TARGET: Target = {
  team: "",
  teamName: "",
  repo: "",
  repoId: null,
  labels: [],
  project: "",
};

/** What the API takes for a destination's target, from what was picked. */
export function targetBody(
  kind: ConnectionKind,
  target: Target,
): Record<string, unknown> {
  if (kind === "linear")
    return {
      teamId: target.team,
      teamName: target.teamName || target.team,
      labelIds: target.labels,
      linearProjectId: target.project || null,
    };
  return { repo: target.repo, repoId: target.repoId, labels: target.labels };
}

export const hasTarget = (kind: ConnectionKind, target: Target) =>
  Boolean(kind === "linear" ? target.team : target.repo);

/** The provider's choices, read live with the connection's credentials. `query` narrows to a team or a repository. */
export function useConnectionOptions(
  orgId: string,
  connectionId: string,
  query: { team?: string; repo?: string },
) {
  const [options, setOptions] = useState<Options | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = `${query.team ?? ""}|${query.repo ?? ""}`;
  useEffect(() => {
    let live = true;
    fresh(loadOptions)(orgId, connectionId, query).then((result) => {
      if (!live) return;
      if (result.ok) {
        setOptions(result.data);
        setError(null);
      } else setError(result.error);
    });
    return () => {
      live = false;
    };
    // `query` is its parts, which `key` stands for.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, connectionId, key]);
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
      <p className="text-caption text-muted-foreground">
        Hold Ctrl or Cmd to pick more than one.
      </p>
    </div>
  );
}

export function TargetPicker({
  idPrefix,
  orgId,
  connectionId,
  kind,
  value,
  onChange,
  disabled,
}: {
  idPrefix: string;
  orgId: string;
  connectionId: string;
  kind: ConnectionKind;
  value: Target;
  onChange: (next: Target) => void;
  disabled: boolean;
}) {
  const linear = kind === "linear";
  const { options, error } = useConnectionOptions(
    orgId,
    connectionId,
    linear ? { team: value.team } : { repo: value.repo },
  );
  const chosen = linear ? value.team : value.repo;
  return (
    <div className="space-y-3">
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="grid gap-3 md:grid-cols-3">
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-target`}>
            {linear ? "Team" : "Repository"}
          </Label>
          <select
            id={`${idPrefix}-target`}
            className={selectClass}
            value={chosen}
            disabled={disabled}
            onChange={(e) =>
              onChange(
                linear
                  ? {
                      ...value,
                      team: e.target.value,
                      teamName:
                        options?.teams?.find((t) => t.id === e.target.value)
                          ?.name ?? "",
                      labels: [],
                      project: "",
                    }
                  : {
                      ...value,
                      repo: e.target.value,
                      repoId:
                        options?.repos?.find((r) => r.name === e.target.value)
                          ?.id ?? null,
                      labels: [],
                    },
              )
            }
          >
            <option value="">{options ? "Choose…" : "Loading…"}</option>
            {(linear ? options?.teams : options?.repos)?.map((item) => (
              <option key={item.id} value={linear ? item.id : item.name}>
                {item.name}
              </option>
            ))}
            {!options && chosen && (
              <option value={chosen}>
                {linear ? value.teamName || chosen : chosen}
              </option>
            )}
          </select>
        </div>
        <Multi
          id={`${idPrefix}-labels`}
          label="Labels (optional)"
          items={options?.labels ?? []}
          value={value.labels}
          onChange={(labels) => onChange({ ...value, labels })}
          disabled={disabled}
        />
        {linear && (
          <div className="space-y-1.5">
            <Label htmlFor={`${idPrefix}-project`}>
              Linear project (optional)
            </Label>
            <select
              id={`${idPrefix}-project`}
              className={selectClass}
              value={value.project}
              disabled={disabled || !value.team}
              onChange={(e) => onChange({ ...value, project: e.target.value })}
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
    </div>
  );
}
