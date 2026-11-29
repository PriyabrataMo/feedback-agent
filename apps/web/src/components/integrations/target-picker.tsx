"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronsUpDown, X } from "lucide-react";
import { loadOptions } from "@/app/dashboard/[orgId]/settings/integrations/actions";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Label } from "@/components/ui/label";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import type { ConnectionKind, Option, Options } from "./types";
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

/** Whether two targets send to the same place with the same labels (in any order) and project. */
export function sameTarget(kind: ConnectionKind, a: Target, b: Target) {
  const labels = (t: Target) => [...t.labels].sort().join("\n");
  return kind === "linear"
    ? a.team === b.team && a.project === b.project && labels(a) === labels(b)
    : a.repo === b.repo && labels(a) === labels(b);
}

/**
 * The provider's choices, read live with the connection's credentials. `query` narrows to a team or a repository;
 * `skip` reads nothing (no team or repository chosen yet).
 */
export function useConnectionOptions(
  orgId: string,
  connectionId: string,
  query: { team?: string; repo?: string },
  skip = false,
) {
  const [state, setState] = useState<{
    key: string;
    options: Options | null;
    error: string | null;
  }>({ key: "", options: null, error: null });
  // Each "Try again" is a read of its own: what it answers is shown, not what the one before it did.
  const [tries, setTries] = useState(0);
  const key = `${connectionId}|${query.team ?? ""}|${query.repo ?? ""}|${tries}`;
  useEffect(() => {
    if (skip) return;
    let live = true;
    fresh(loadOptions)(orgId, connectionId, query).then((result) => {
      if (!live) return;
      setState(
        result.ok
          ? { key, options: result.data, error: null }
          : { key, options: null, error: result.error },
      );
    });
    return () => {
      live = false;
    };
    // `query` is its parts, which `key` stands for.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, key, skip]);
  // What was read for another team or repository is not shown for this one.
  const current = !skip && state.key === key;
  return {
    options: current ? state.options : null,
    error: current ? state.error : null,
    loading: !skip && !current,
    retry: () => setTries((n) => n + 1),
  };
}

const contains = (value: string, search: string, keywords?: string[]) =>
  (keywords?.join(" ") ?? value).toLowerCase().includes(search.toLowerCase())
    ? 1
    : 0;

/**
 * A searchable picker: a button that opens a list to type into. One choice closes it and focus goes back to the
 * button; with `multiple` the list stays open and each item is ticked (`aria-checked`) or not.
 */
function Picker({
  id,
  label,
  search,
  items,
  chosen,
  shown,
  onPick,
  multiple = false,
  loading,
  empty,
  disabled,
}: {
  id: string;
  label: string;
  /** The search box's name, as "Search repositories". */
  search: string;
  items: Option[];
  chosen: string[];
  /** What the button says. */
  shown: string;
  onPick: (item: Option) => void;
  multiple?: boolean;
  loading: boolean;
  empty: string;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  // A single choice opens on what is chosen, scrolled to, so a long list does not start from the top.
  useEffect(() => {
    if (!open || multiple) return;
    const frame = requestAnimationFrame(() =>
      list.current
        ?.querySelector('[aria-selected="true"]')
        ?.scrollIntoView({ block: "nearest" }),
    );
    return () => cancelAnimationFrame(frame);
  }, [open, multiple]);
  return (
    <div className="min-w-0 space-y-1.5">
      <Label id={`${id}-label`} htmlFor={id}>
        {label}
      </Label>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={
            <Button
              id={id}
              type="button"
              variant="outline"
              // A select-only combobox: named by its label, and its text is the value it holds.
              role="combobox"
              aria-labelledby={`${id}-label`}
              className="w-full justify-between font-normal max-sm:h-11"
            />
          }
          disabled={disabled}
        >
          <span className="truncate">{shown}</span>
          <ChevronsUpDown
            aria-hidden="true"
            className="size-4 shrink-0 opacity-50"
          />
        </PopoverTrigger>
        <PopoverContent initialFocus={input}>
          <Command
            label={search}
            filter={contains}
            loop
            defaultValue={multiple ? undefined : chosen[0]}
          >
            <CommandInput ref={input} placeholder={`${search}…`} />
            <CommandList
              ref={list}
              aria-multiselectable={multiple || undefined}
            >
              <CommandEmpty>{loading ? "Loading…" : empty}</CommandEmpty>
              {items.map((item) => {
                const on = chosen.includes(item.id);
                return (
                  <CommandItem
                    key={item.id}
                    value={item.id}
                    keywords={[item.name ?? item.id]}
                    aria-checked={multiple ? on : undefined}
                    onSelect={() => {
                      onPick(item);
                      if (!multiple) setOpen(false);
                    }}
                  >
                    <Check
                      aria-hidden="true"
                      className={on ? "opacity-100" : "opacity-0"}
                    />
                    <span className="truncate">{item.name ?? item.id}</span>
                  </CommandItem>
                );
              })}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
    </div>
  );
}

/** The chosen labels, each with a button that takes it off. */
function Chips({
  names,
  onRemove,
  disabled,
}: {
  names: { id: string; name: string }[];
  onRemove: (id: string) => void;
  disabled: boolean;
}) {
  if (names.length === 0) return null;
  return (
    <ul aria-label="Chosen labels" className="flex flex-wrap gap-1.5">
      {names.map(({ id, name }) => (
        <li
          key={id}
          className="flex items-center gap-1 rounded-full border border-border bg-muted py-0.5 pr-1 pl-2.5 text-caption font-medium text-foreground"
        >
          {name}
          <button
            type="button"
            aria-label={`Remove ${name}`}
            disabled={disabled}
            onClick={() => onRemove(id)}
            className="grid size-5 place-items-center rounded-full text-muted-foreground outline-none hover:bg-background hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 max-sm:size-7"
          >
            <X aria-hidden="true" className="size-3" />
          </button>
        </li>
      ))}
    </ul>
  );
}

const NONE: Option = { id: "-", name: "None" };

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
  const chosen = linear ? value.team : value.repo;
  // The teams or repositories are read once; a team's labels and projects, or a repository's labels, for each choice.
  const base = useConnectionOptions(orgId, connectionId, {});
  const detail = useConnectionOptions(
    orgId,
    connectionId,
    linear ? { team: chosen } : { repo: chosen },
    !chosen,
  );
  const targets = (linear ? base.options?.teams : base.options?.repos) ?? [];
  const labels = detail.options?.labels ?? [];
  const projects = detail.options?.projects ?? [];
  const none = base.options !== null && targets.length === 0;
  const error = base.error ?? detail.error;
  const things = linear ? "teams" : "repositories";
  const labelName = (id: string) => labels.find((l) => l.id === id)?.name ?? id;
  // A Linear label is stored by id: its chip waits for the name rather than show the id first.
  const named = !linear || !detail.loading;
  const projectName = value.project
    ? (projects.find((p) => p.id === value.project)?.name ??
      (detail.loading ? "Loading…" : value.project))
    : "None";
  return (
    <div className="space-y-3">
      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-2 text-sm text-destructive"
        >
          <span>
            Could not load the {base.error ? things : "labels"}: {error}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => (base.error ? base.retry() : detail.retry())}
          >
            Try again
          </Button>
        </div>
      )}
      {none && (
        <p className="text-sm text-muted-foreground">
          {linear
            ? "These credentials see no Linear team."
            : "This token cannot open issues in any repository. Give it Issues: Read and write on a repository, then connect again."}
        </p>
      )}
      <div className="grid gap-3 md:grid-cols-3">
        <Picker
          id={`${idPrefix}-target`}
          label={linear ? "Team" : "Repository"}
          search={linear ? "Search teams" : "Search repositories"}
          items={
            linear
              ? targets
              : targets.map((r) => ({ ...r, id: r.name ?? r.id }))
          }
          chosen={chosen ? [chosen] : []}
          shown={
            chosen
              ? linear
                ? value.teamName ||
                  targets.find((t) => t.id === chosen)?.name ||
                  chosen
                : chosen
              : base.loading
                ? `Loading ${things}…`
                : base.error
                  ? `Could not load ${things}`
                  : linear
                    ? "Choose a team"
                    : "Choose a repository"
          }
          onPick={(item) => {
            if (item.id === chosen) return;
            onChange(
              linear
                ? {
                    ...value,
                    team: item.id,
                    teamName: item.name ?? "",
                    labels: [],
                    project: "",
                  }
                : {
                    ...value,
                    repo: item.id,
                    repoId: targets.find((r) => r.name === item.id)?.id ?? null,
                    labels: [],
                  },
            );
          }}
          loading={base.loading}
          empty={
            base.error
              ? `Could not load ${things}.`
              : linear
                ? "No team matches."
                : "No repository matches."
          }
          disabled={disabled || none}
        />
        <div className="min-w-0 space-y-2">
          <Picker
            id={`${idPrefix}-labels`}
            label="Labels (optional)"
            search="Search labels"
            items={labels}
            chosen={value.labels}
            shown={
              value.labels.length > 0
                ? `${value.labels.length} chosen`
                : detail.loading
                  ? "Loading labels…"
                  : labels.length === 0 && chosen && !detail.error
                    ? `None in this ${linear ? "team" : "repository"}`
                    : "No labels"
            }
            multiple
            onPick={(item) =>
              onChange({
                ...value,
                labels: value.labels.includes(item.id)
                  ? value.labels.filter((l) => l !== item.id)
                  : [...value.labels, item.id],
              })
            }
            loading={detail.loading}
            empty={
              detail.error
                ? "Could not load labels."
                : labels.length
                  ? "No label matches."
                  : `This ${linear ? "team" : "repository"} has no labels.`
            }
            disabled={disabled || !chosen}
          />
          <Chips
            names={
              named
                ? value.labels.map((id) => ({ id, name: labelName(id) }))
                : []
            }
            onRemove={(id) =>
              onChange({
                ...value,
                labels: value.labels.filter((l) => l !== id),
              })
            }
            disabled={disabled}
          />
        </div>
        {linear && (
          <Picker
            id={`${idPrefix}-project`}
            label="Linear project (optional)"
            search="Search projects"
            items={[NONE, ...projects]}
            chosen={[value.project || NONE.id]}
            shown={projectName}
            onPick={(item) =>
              onChange({
                ...value,
                project: item.id === NONE.id ? "" : item.id,
              })
            }
            loading={detail.loading}
            empty="No project matches."
            disabled={disabled || !chosen}
          />
        )}
      </div>
    </div>
  );
}
