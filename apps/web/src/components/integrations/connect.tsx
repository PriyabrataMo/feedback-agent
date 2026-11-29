"use client";

import { useState, useTransition } from "react";
import { ExternalLink, Hash, Webhook } from "lucide-react";
import { toast } from "sonner";
import { startConnect } from "@/app/dashboard/[orgId]/settings/integrations/actions";
import { CopyButton } from "@/components/app/copy";
import { selectClass } from "@/components/app/confirm";
import { Field } from "@/components/app/field";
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
import { Label } from "@/components/ui/label";
import { changes, reloadIntegrations } from "@/lib/query/changes";
import { GitHubMark, LinearMark } from "./logos";
import {
  NO_TARGET,
  TargetPicker,
  hasTarget,
  targetBody,
  type Target,
} from "./target-picker";
import {
  AUTH_LABEL,
  PROVIDER_LABEL,
  type Connection,
  type ConnectionKind,
  type Providers,
} from "./types";
import { fresh } from "@/lib/stale-build";

type Ids = { orgId: string; projectId: string };

export const EVENT_LABEL: Record<string, string> = {
  "session.completed": "Session completed",
  "ticket.created": "Ticket created",
};

/** What each provider's credentials look like, and where a person makes one. */
const CREDENTIAL = {
  linear: {
    oauth: "Connect Linear",
    title: "Connect Linear with an API key",
    description:
      "Create a personal API key in Linear under Settings → Security & access. It is encrypted and never shown again.",
    help: "https://linear.app/settings/account/security",
    label: "API key",
    placeholder: "lin_api_…",
    save: (orgId: string, value: string) =>
      changes.connectLinearKey(orgId, value),
  },
  github: {
    oauth: "Install GitHub App",
    title: "Connect GitHub with a token",
    description:
      "A fine-grained personal access token with Issues: read and write on the repositories you want reports in. It is encrypted and never shown again.",
    help: "https://github.com/settings/personal-access-tokens/new",
    label: "Token",
    placeholder: "github_pat_…",
    save: (orgId: string, value: string) =>
      changes.connectGitHubToken(orgId, value),
  },
} as const;

const canOAuth = (providers: Providers, kind: ConnectionKind) =>
  kind === "linear" ? providers.linear.oauth : providers.github.app;

function ProviderCard({
  title,
  body,
  icon,
  children,
}: {
  title: string;
  body: string;
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col justify-between gap-4 rounded-card border border-border bg-card p-4">
      <div className="space-y-1">
        <h3 className="flex items-center gap-2 font-semibold">
          {icon}
          {title}
        </h3>
        <p className="text-body text-muted-foreground">{body}</p>
      </div>
      <div className="flex flex-wrap gap-2">{children}</div>
    </div>
  );
}

/** Linear's sign-in or GitHub's install page. `projectId` is where the person comes back to. */
function OAuthButton({
  orgId,
  kind,
  projectId,
}: {
  orgId: string;
  kind: ConnectionKind;
  projectId?: string;
}) {
  const [pending, start] = useTransition();
  return (
    <Button
      type="button"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await fresh(startConnect)(orgId, kind, projectId);
          if (result.ok) window.location.assign(result.data.url);
          else toast.error(result.error);
        })
      }
    >
      {pending ? "Opening…" : CREDENTIAL[kind].oauth}
    </Button>
  );
}

/**
 * Paste a key or a token: it is checked with the provider first, and a refused one stays in the box to be
 * corrected (onSubmit, not a form action, for that).
 */
function CredentialForm({
  orgId,
  kind,
  idPrefix,
  onConnected,
}: {
  orgId: string;
  kind: ConnectionKind;
  idPrefix: string;
  onConnected: (connection: Connection) => void;
}) {
  const spec = CREDENTIAL[kind];
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const value = String(
          new FormData(event.currentTarget).get("value") ?? "",
        );
        setError(null);
        start(async () => {
          const result = await spec.save(orgId, value);
          if (!result.ok) return setError(result.error);
          toast.success("Connected");
          onConnected(result.data);
        });
      }}
    >
      <Field id={`${idPrefix}-credential`} label={spec.label} error={error}>
        {(control) => (
          <Input
            {...control}
            name="value"
            type="password"
            autoComplete="off"
            placeholder={spec.placeholder}
            required
          />
        )}
      </Field>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <a
          href={spec.help}
          target="_blank"
          rel="noreferrer noopener"
          className="inline-flex w-fit items-center gap-1 text-sm font-medium text-primary hover:underline"
        >
          Where do I find this?
          <ExternalLink aria-hidden="true" className="size-3.5" />
          <span className="sr-only">(opens in a new tab)</span>
        </a>
        <Button type="submit" disabled={pending}>
          {pending ? "Checking…" : "Connect"}
        </Button>
      </div>
    </form>
  );
}

function CredentialDialog({
  orgId,
  kind,
  trigger,
}: {
  orgId: string;
  kind: ConnectionKind;
  trigger: string;
}) {
  const spec = CREDENTIAL[kind];
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger render={<Button variant="outline" />}>
        {trigger}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{spec.title}</DialogTitle>
          <DialogDescription>{spec.description}</DialogDescription>
        </DialogHeader>
        <CredentialForm
          orgId={orgId}
          kind={kind}
          idPrefix={`dialog-${kind}`}
          onConnected={() => setOpen(false)}
        />
        <DialogFooter>
          <DialogClose render={<Button type="button" variant="outline" />}>
            Cancel
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Connect Linear or GitHub for the whole organisation. */
export function ConnectCards({
  orgId,
  providers,
}: {
  orgId: string;
  providers: Providers;
}) {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <ProviderCard
        title="Linear"
        body="Connect a Linear workspace once. Any project can then send its reports there, as issues in the team it picks."
        icon={<LinearMark className="size-4" />}
      >
        {providers.linear.oauth && <OAuthButton orgId={orgId} kind="linear" />}
        <CredentialDialog
          orgId={orgId}
          kind="linear"
          trigger={
            providers.linear.oauth
              ? "Use an API key"
              : "Connect with an API key"
          }
        />
      </ProviderCard>
      <ProviderCard
        title="GitHub"
        body="Connect a GitHub account or organisation once. Any project can then open issues in the repository it picks."
        icon={<GitHubMark className="size-4" />}
      >
        {providers.github.app && <OAuthButton orgId={orgId} kind="github" />}
        <CredentialDialog
          orgId={orgId}
          kind="github"
          trigger={
            providers.github.app ? "Use a token" : "Connect with a token"
          }
        />
      </ProviderCard>
    </div>
  );
}

// --- a project's destinations -----------------------------------------------------------------------

/** Shown once: the API never returns a signing secret again. */
export function SecretOnce({
  secret,
  onDone,
}: {
  secret: string;
  onDone: () => void;
}) {
  return (
    <div className="space-y-3">
      <p className="text-body">
        Copy the signing secret now. It will not be shown again.
      </p>
      <div className="flex items-center gap-2">
        <code className="sb-code min-w-0 flex-1 truncate rounded border border-border px-2 py-1.5">
          {secret}
        </code>
        <CopyButton value={secret} />
      </div>
      <DialogFooter>
        <Button onClick={onDone}>Done</Button>
      </DialogFooter>
    </div>
  );
}

function NewWebhook({ ids, events }: { ids: Ids; events: string[] }) {
  const [open, setOpen] = useState(false);
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const close = () => {
    setOpen(false);
    setSecret(null);
    setError(null);
    void reloadIntegrations(ids.orgId, ids.projectId);
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => (next ? setOpen(true) : close())}
    >
      <DialogTrigger render={<Button />}>Add webhook</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add a webhook</DialogTitle>
          <DialogDescription>
            Each event is POSTed as JSON and signed with HMAC-SHA256 in the
            Showbug-Signature header.
          </DialogDescription>
        </DialogHeader>
        {secret ? (
          <SecretOnce secret={secret} onDone={close} />
        ) : (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              setError(null);
              start(async () => {
                const result = await changes.createWebhook(
                  ids.orgId,
                  ids.projectId,
                  String(form.get("url") ?? "").trim(),
                  form.getAll("events").map(String),
                );
                if (!result.ok) return setError(result.error);
                setSecret(result.data.secret);
                toast.success("Webhook added");
              });
            }}
          >
            <Field id="webhook-url" label="Endpoint URL" error={error}>
              {(control) => (
                <Input
                  {...control}
                  name="url"
                  type="url"
                  placeholder="https://example.com/hooks/showbug"
                  required
                />
              )}
            </Field>
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Events</legend>
              {events.map((event) => (
                <label
                  key={event}
                  className="flex items-center gap-2 text-body"
                >
                  <input
                    type="checkbox"
                    name="events"
                    value={event}
                    defaultChecked
                  />
                  {EVENT_LABEL[event] ?? event}
                  <code className="sb-code text-muted-foreground">{event}</code>
                </label>
              ))}
            </fieldset>
            <DialogFooter>
              <DialogClose render={<Button type="button" variant="outline" />}>
                Cancel
              </DialogClose>
              <Button type="submit" disabled={pending}>
                {pending ? "Saving…" : "Add webhook"}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** A Slack channel: its incoming webhook URL (sealed, never shown again) and which reports it gets. */
function NewSlack({ ids }: { ids: Ids }) {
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
      <DialogTrigger render={<Button />}>Add Slack</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Post reports to Slack</DialogTitle>
          <DialogDescription>
            In Slack, add the Incoming Webhooks app to the channel and copy its
            webhook URL. It is encrypted here and never shown again.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            setError(null);
            start(async () => {
              const result = await changes.createSlack(
                ids.orgId,
                ids.projectId,
                String(form.get("url") ?? "").trim(),
                form.get("minSeverity") === "high" ? "high" : "any",
              );
              if (!result.ok) return setError(result.error);
              setOpen(false);
              toast.success("Slack added");
            });
          }}
        >
          <Field id="slack-url" label="Webhook URL" error={error}>
            {(control) => (
              <Input
                {...control}
                name="url"
                type="url"
                autoComplete="off"
                placeholder="https://hooks.slack.com/services/…"
                required
              />
            )}
          </Field>
          <div className="space-y-1">
            <Label htmlFor="slack-min">Post</Label>
            <select
              id="slack-min"
              name="minSeverity"
              className={`${selectClass} w-full`}
              defaultValue="any"
            >
              <option value="any">Every report</option>
              <option value="high">Only high and critical reports</option>
            </select>
          </div>
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={pending}>
              {pending ? "Saving…" : "Add Slack"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const NEW = "new";

/**
 * Send this project's reports to Linear or GitHub: pick a connection the organisation already has or connect a
 * new one right here, then choose the team or repository. Nothing is saved until "Add destination", so a report
 * never arrives at a destination that is half set up.
 */
function AddTracker({
  ids,
  kind,
  providers,
  connections,
  defaultOpen = false,
  defaultConnection,
}: {
  ids: Ids;
  kind: ConnectionKind;
  providers: Providers;
  connections: Connection[];
  defaultOpen?: boolean;
  defaultConnection?: string | null;
}) {
  const provider = PROVIDER_LABEL[kind];
  const mine = connections.filter((c) => c.kind === kind);
  const usable = mine.filter((c) => c.status === "active");
  const [open, setOpen] = useState(defaultOpen);
  const [choice, setChoice] = useState(
    usable.find((c) => c.id === defaultConnection)?.id ?? usable[0]?.id ?? NEW,
  );
  const [target, setTarget] = useState<Target>(NO_TARGET);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const reset = () => {
    setTarget(NO_TARGET);
    setError(null);
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) reset();
      }}
    >
      <DialogTrigger render={<Button />}>
        Add {kind === "linear" ? "Linear" : "GitHub"} destination
      </DialogTrigger>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            Send reports to {kind === "linear" ? "Linear" : "GitHub Issues"}
          </DialogTitle>
          <DialogDescription>
            Pick a {provider} connection your organisation already has, or
            connect a new one. Then choose where this project&apos;s reports go.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor={`add-${kind}-connection`}>Connection</Label>
            <select
              id={`add-${kind}-connection`}
              className={`${selectClass} w-full`}
              value={choice}
              disabled={pending}
              onChange={(e) => {
                setChoice(e.target.value);
                reset();
              }}
            >
              {mine.map((c) => (
                <option
                  key={c.id}
                  value={c.id}
                  disabled={c.status !== "active"}
                >
                  {c.account.name || provider} · {AUTH_LABEL[c.auth]}
                  {c.status !== "active" ? " (needs reconnecting)" : ""}
                </option>
              ))}
              <option value={NEW}>Connect {provider}…</option>
            </select>
          </div>

          {choice === NEW ? (
            <div className="space-y-3 rounded-card border border-border p-4">
              {canOAuth(providers, kind) && (
                <div className="flex flex-wrap items-center gap-3">
                  <OAuthButton
                    orgId={ids.orgId}
                    kind={kind}
                    projectId={ids.projectId}
                  />
                  <span className="text-sm text-muted-foreground">
                    or paste {kind === "linear" ? "an API key" : "a token"}
                  </span>
                </div>
              )}
              <CredentialForm
                orgId={ids.orgId}
                kind={kind}
                idPrefix={`add-${kind}`}
                onConnected={(connection) => setChoice(connection.id)}
              />
            </div>
          ) : (
            <>
              <TargetPicker
                key={choice}
                idPrefix={`add-${kind}`}
                orgId={ids.orgId}
                connectionId={choice}
                kind={kind}
                value={target}
                onChange={setTarget}
                disabled={pending}
              />
              {error && (
                <p
                  role="alert"
                  className="text-sm font-medium text-destructive"
                >
                  {error}
                </p>
              )}
            </>
          )}
        </div>
        <DialogFooter>
          <DialogClose render={<Button type="button" variant="outline" />}>
            Cancel
          </DialogClose>
          <Button
            type="button"
            disabled={pending || choice === NEW || !hasTarget(kind, target)}
            onClick={() =>
              start(async () => {
                setError(null);
                const result = await changes.createDestination(
                  ids.orgId,
                  ids.projectId,
                  { kind, connectionId: choice, ...targetBody(kind, target) },
                );
                if (!result.ok) return setError(result.error);
                toast.success("Destination added");
                setOpen(false);
                reset();
              })
            }
          >
            {pending ? "Adding…" : "Add destination"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The ways to send this project's reports somewhere: Linear, GitHub or a webhook. */
export function AddCards({
  ids,
  providers,
  connections,
  returned,
}: {
  ids: Ids;
  providers: Providers;
  connections: Connection[];
  /** The connection the person has just made at the provider and been sent back with: open its dialog. */
  returned?: Connection | null;
}) {
  const card = (kind: ConnectionKind) => {
    const have = connections.filter((c) => c.kind === kind).length;
    return (
      <ProviderCard
        key={kind}
        title={kind === "linear" ? "Linear" : "GitHub Issues"}
        body={
          kind === "linear"
            ? "Create a Linear issue for every finished report, in the team you pick."
            : "Open a GitHub issue for every finished report, in the repository you pick, with your labels."
        }
        icon={
          kind === "linear" ? (
            <LinearMark className="size-4" />
          ) : (
            <GitHubMark className="size-4" />
          )
        }
      >
        <AddTracker
          ids={ids}
          kind={kind}
          providers={providers}
          connections={connections}
          defaultOpen={returned?.kind === kind}
          defaultConnection={returned?.kind === kind ? returned.id : null}
        />
        <span className="self-center text-sm text-muted-foreground">
          {have === 0
            ? "Nothing connected yet"
            : `${have} connection${have === 1 ? "" : "s"} to choose from`}
        </span>
      </ProviderCard>
    );
  };
  return (
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
      {card("linear")}
      {card("github")}
      <ProviderCard
        title="Webhook"
        body="Send signed JSON events to your own endpoint. A failed delivery is retried up to 12 times over several hours."
        icon={<Webhook aria-hidden="true" className="size-4" />}
      >
        <NewWebhook ids={ids} events={providers.webhook.events} />
      </ProviderCard>
      <ProviderCard
        title="Slack"
        body="Post each finished report to a channel, with its severity, summary and a link to the replay."
        icon={<Hash aria-hidden="true" className="size-4" />}
      >
        <NewSlack ids={ids} />
      </ProviderCard>
    </div>
  );
}
