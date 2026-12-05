"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { Plus } from "lucide-react";
import { cn } from "@/lib/cn";
import type {
  ApiToken,
  CreatedApiToken,
  TokenScope,
} from "@/app/dashboard/[orgId]/settings/tokens/actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { changes } from "@/lib/query/changes";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FormError, Lozenge, type Tone } from "./bits";
import { ConfirmButton, selectClass } from "./confirm";
import { CodeBlock, CopyButton } from "./copy";
import { LocalTime } from "./local-time";
import { time, useSort } from "./sort";
import { useFocusError } from "./focus-error";
import { Form } from "./until-hydrated";

const EXPIRY_DAYS = [7, 30, 90, 180, 365];
const DEFAULT_DAYS = 30;
/** Permission badges a table row shows before "+N". */
const SHOWN = 3;

const resourceOf = (scope: string) => scope.split(":")[0];
const NO_SCOPES = "Choose at least one permission.";

/** The form's groups, in this order. The API's catalogue decides which scopes exist. */
const RESOURCES: Record<string, string> = {
  org: "Organisation",
  projects: "Projects",
  keys: "SDK keys",
  members: "Members",
  integrations: "Integrations",
  sessions: "Sessions",
  audit: "Audit log",
};

const PRESETS: {
  label: string;
  hint: string;
  includes: (scope: string) => boolean;
}[] = [
  {
    label: "Read-only",
    hint: "View everything, change nothing.",
    includes: (scope) => scope.endsWith(":read"),
  },
  {
    label: "Developer",
    hint: "Projects, SDK keys and integrations, plus viewing sessions.",
    includes: (scope) =>
      ["projects", "keys", "integrations"].includes(resourceOf(scope)) ||
      scope === "sessions:read",
  },
  { label: "Full access", hint: "Every permission.", includes: () => true },
];

const STATUS: Record<string, [Tone, string]> = {
  active: ["green", "Active"],
  expired: ["yellow", "Expired"],
  revoked: ["red", "Revoked"],
};

const titleOf = (resource: string) =>
  RESOURCES[resource] ?? resource.charAt(0).toUpperCase() + resource.slice(1);

/** `write` includes `read` of the same resource: it shows as ticked and is left out of the request. */
const included = (scope: string, picked: Set<string>) =>
  scope.endsWith(":read") && picked.has(`${resourceOf(scope)}:write`);

function groupByResource(scopes: TokenScope[]) {
  const order = Object.keys(RESOURCES);
  const rank = (resource: string) => {
    const i = order.indexOf(resource);
    return i < 0 ? order.length : i;
  };
  const groups = new Map<string, TokenScope[]>();
  for (const scope of scopes) {
    const resource = resourceOf(scope.name);
    groups.set(resource, [...(groups.get(resource) ?? []), scope]);
  }
  return [...groups].sort(([a], [b]) => rank(a) - rank(b));
}

/** Wraps a long command instead of scrolling it under the copy button. */
const WRAP = "bg-card [&_pre]:break-words [&_pre]:whitespace-pre-wrap";

/** Shown once: the API never returns the secret again, and dismissing this drops it from the page. */
function NewTokenPanel({
  token,
  apiUrl,
  onDone,
}: {
  token: CreatedApiToken;
  apiUrl: string;
  onDone: () => void;
}) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    panel.current?.focus();
  }, []);
  const mcp = `claude mcp add --transport http showbug ${apiUrl}/mcp --header "Authorization: Bearer ${token.token}"`;
  const cli = `SHOWBUG_TOKEN=${token.token} bunx @showbug/cli whoami`;

  return (
    <section
      ref={panel}
      tabIndex={-1}
      aria-labelledby="new-token-title"
      className="space-y-4 rounded-md border-l-4 border-l-primary bg-accent p-4 outline-none"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="new-token-title" className="font-semibold">
          Token “{token.name}” created
        </h3>
        <Lozenge tone="yellow">Shown once</Lozenge>
      </div>
      <p className="text-body">
        <strong>Copy it now.</strong> Showbug cannot show it again. If you lose
        it, revoke it and create another. It stops working on{" "}
        <LocalTime iso={token.expiresAt} dateOnly />.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="sb-code min-w-0 flex-1 rounded border border-border bg-card px-2 py-1.5 break-all select-all">
          {token.token}
        </code>
        <CopyButton value={token.token} label="Copy token" />
      </div>
      <div className="space-y-1.5">
        <p className="text-sm font-semibold">Add it to Claude Code</p>
        <CodeBlock code={mcp} className={WRAP} />
      </div>
      <div className="space-y-1.5">
        <p className="text-sm font-semibold">Check it with the CLI</p>
        <CodeBlock code={cli} className={WRAP} />
      </div>
      <div className="flex justify-end">
        <Button onClick={onDone}>Done</Button>
      </div>
    </section>
  );
}

export function NewTokenForm({
  orgId,
  scopes,
  apiUrl,
}: {
  orgId: string;
  scopes: TokenScope[];
  apiUrl: string;
}) {
  const [pending, start] = useTransition();
  const [name, setName] = useState("");
  const [days, setDays] = useState(DEFAULT_DAYS);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState<{ message: string } | null>(null);
  const [created, setCreated] = useState<CreatedApiToken | null>(null);
  const form = useFocusError(error);
  // The one error about the permissions: said under them, and the boxes are marked.
  const noScopes = error?.message === NO_SCOPES;

  function toggle(scope: string, on: boolean) {
    setPicked((prev) => {
      const next = new Set(prev);
      if (on) next.add(scope);
      else next.delete(scope);
      return next;
    });
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const granted = [...picked].filter((scope) => !included(scope, picked));
    if (granted.length === 0) {
      return setError({ message: NO_SCOPES });
    }
    setError(null);
    start(async () => {
      const result = await changes.createToken(
        orgId,
        name.trim(),
        granted,
        days,
      );
      if (!result.ok) return setError({ message: result.error });
      setCreated(result.data);
      setName("");
      setPicked(new Set());
    });
  }

  return (
    <div className="space-y-5">
      <p role="status" className="sr-only">
        {created && "Token created. Copy it now: it will not be shown again."}
      </p>
      {created && (
        <NewTokenPanel
          key={created.id}
          token={created}
          apiUrl={apiUrl}
          onDone={() => setCreated(null)}
        />
      )}
      <Form ref={form} onSubmit={submit} className="max-w-[45rem] space-y-5">
        <div className="flex flex-wrap items-start gap-4">
          <div className="max-w-md min-w-64 flex-1 space-y-1.5">
            <Label htmlFor="token-name">Name</Label>
            <Input
              id="token-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
              maxLength={80}
              placeholder="GitHub Actions"
              aria-describedby="token-name-hint"
            />
            <p id="token-name-hint" className="text-sm text-muted-foreground">
              What will use it. Up to 80 characters.
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="token-expiry">Expires after</Label>
            <select
              id="token-expiry"
              className={selectClass}
              value={days}
              onChange={(event) => setDays(Number(event.target.value))}
            >
              {EXPIRY_DAYS.map((n) => (
                <option key={n} value={n}>
                  {n} days
                </option>
              ))}
            </select>
          </div>
        </div>

        <fieldset
          className="min-w-0 space-y-3"
          aria-describedby={
            noScopes
              ? "token-scopes-hint token-scopes-error"
              : "token-scopes-hint"
          }
        >
          <legend className="text-sm font-semibold">Permissions</legend>
          <p id="token-scopes-hint" className="text-sm text-muted-foreground">
            Write includes read. A token can only do what your own role allows,
            and never more than an admin can.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">Quick pick</span>
            {PRESETS.map((preset) => (
              <Button
                key={preset.label}
                type="button"
                variant="outline"
                size="sm"
                title={preset.hint}
                onClick={() =>
                  setPicked(
                    new Set(scopes.map((s) => s.name).filter(preset.includes)),
                  )
                }
              >
                {preset.label}
              </Button>
            ))}
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {groupByResource(scopes).map(([resource, items]) => (
              <div
                key={resource}
                role="group"
                aria-labelledby={`scope-group-${resource}`}
                className="min-w-0 overflow-hidden rounded-card border border-border"
              >
                <p
                  id={`scope-group-${resource}`}
                  className="border-b border-border bg-muted/40 px-3 py-2 text-body font-semibold"
                >
                  {titleOf(resource)}
                </p>
                <div className="space-y-3 p-3">
                  {items.map(({ name: scope, description }) => {
                    const id = `scope-${scope.replace(/\W/g, "-")}`;
                    const implied = included(scope, picked);
                    return (
                      <label key={scope} className="flex items-start gap-2.5">
                        <input
                          type="checkbox"
                          className="mt-1 size-4 shrink-0 accent-primary"
                          checked={implied || picked.has(scope)}
                          disabled={implied}
                          aria-invalid={noScopes || undefined}
                          onChange={(event) =>
                            toggle(scope, event.target.checked)
                          }
                          aria-labelledby={`${id}-name`}
                          aria-describedby={`${id}-hint`}
                        />
                        <span className="min-w-0">
                          <code id={`${id}-name`} className="sb-code">
                            {scope}
                          </code>
                          <span
                            id={`${id}-hint`}
                            className="block text-sm text-muted-foreground"
                          >
                            {description}
                            {implied && " Included with write."}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </fieldset>

        <FormError id="token-scopes-error" message={error?.message} />
        <Button type="submit" disabled={pending}>
          <Plus aria-hidden="true" />
          {pending ? "Creating…" : "Create token"}
        </Button>
      </Form>
    </div>
  );
}

function Permissions({ scopes }: { scopes: string[] }) {
  const rest = scopes.slice(SHOWN);
  return (
    <ul aria-label="Permissions" className="flex max-w-72 flex-wrap gap-1">
      {scopes.slice(0, SHOWN).map((scope) => (
        <li key={scope}>
          <Badge variant="secondary" className="font-mono font-normal">
            {scope}
          </Badge>
        </li>
      ))}
      {rest.length > 0 && (
        <li>
          <Badge variant="outline" title={rest.join(", ")}>
            +{rest.length}
            <span className="sr-only"> more: {rest.join(", ")}</span>
          </Badge>
        </li>
      )}
    </ul>
  );
}

function TokenRow({ orgId, token }: { orgId: string; token: ApiToken }) {
  const live = token.status === "active";
  const [tone, label] = STATUS[token.status] ?? ["neutral", token.status];
  return (
    <TableRow className={cn(!live && "text-muted-foreground")}>
      <TableCell className="max-w-56 pl-5">
        <span className="block truncate font-medium" title={token.name}>
          {token.name}
        </span>
        <code className="sb-code text-muted-foreground">sbp_…{token.hint}</code>
      </TableCell>
      <TableCell className={cn(!live && "opacity-70")}>
        <Permissions scopes={token.scopes} />
      </TableCell>
      <TableCell>
        <Lozenge tone={tone}>{label}</Lozenge>
      </TableCell>
      <TableCell>
        <LocalTime iso={token.createdAt} dateOnly />
      </TableCell>
      <TableCell>
        <LocalTime iso={token.expiresAt} dateOnly />
      </TableCell>
      <TableCell>
        <LocalTime iso={token.lastUsedAt} />
      </TableCell>
      <TableCell className="pr-5 text-right">
        {live && (
          <ConfirmButton
            label="Revoke"
            title={`Revoke “${token.name}”?`}
            body="Anything using this token is refused immediately. This cannot be undone; you would create a new token."
            confirm="Revoke token"
            done="Token revoked"
            action={() => changes.revokeToken(orgId, token.id)}
          />
        )}
      </TableCell>
    </TableRow>
  );
}

export function TokensTable({
  orgId,
  tokens,
}: {
  orgId: string;
  tokens: ApiToken[];
}) {
  const { sorted, head } = useSort(
    tokens,
    {
      name: (t) => t.name.toLowerCase(),
      status: (t) => t.status,
      created: (t) => time(t.createdAt),
      expires: (t) => time(t.expiresAt),
      used: (t) => time(t.lastUsedAt),
    },
    { key: "created", desc: true },
  );

  return (
    <Table>
      <TableHeader>
        <TableRow>
          {head("name", "Name", "pl-5")}
          <TableHead>Permissions</TableHead>
          {head("status", "Status")}
          {head("created", "Created")}
          {head("expires", "Expires")}
          {head("used", "Last used")}
          <TableHead className="pr-5">
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sorted.map((token) => (
          <TokenRow key={token.id} orgId={orgId} token={token} />
        ))}
      </TableBody>
    </Table>
  );
}
