"use client";

import { useState, useTransition } from "react";
import { ExternalLink, Webhook } from "lucide-react";
import { toast } from "sonner";
import { startConnect } from "@/app/dashboard/[orgId]/projects/[projectId]/integrations/actions";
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
import { changes, reloadIntegrations } from "@/lib/query/changes";
import { CopyButton } from "@/components/app/copy";
import { Field } from "@/components/app/field";
import { GitHubMark, LinearMark } from "./logos";
import type { Providers } from "./types";

type Ids = { orgId: string; projectId: string };

const EVENT_LABEL: Record<string, string> = {
  "session.completed": "Session completed",
  "ticket.created": "Ticket created",
};

function ProviderCard({
  title,
  body,
  icon,
  children,
}: {
  title: string;
  body: string;
  icon?: React.ReactNode;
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

function Redirect({
  ids,
  provider,
  label,
}: {
  ids: Ids;
  provider: "linear" | "github";
  label: string;
}) {
  const [pending, start] = useTransition();
  return (
    <Button
      type="button"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await startConnect(ids.orgId, ids.projectId, provider);
          if (result.ok) window.location.assign(result.data.url);
          else toast.error(result.error);
        })
      }
    >
      {pending ? "Opening…" : label}
    </Button>
  );
}

function SecretField({
  ids,
  title,
  description,
  label,
  placeholder,
  help,
  trigger,
  save,
}: {
  ids: Ids;
  title: string;
  description: React.ReactNode;
  label: string;
  placeholder: string;
  /** Where at the provider a person makes the key or token. */
  help: string;
  trigger: string;
  save: (
    orgId: string,
    projectId: string,
    value: string,
  ) => Promise<{ ok: boolean; error?: string }>;
}) {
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
      <DialogTrigger render={<Button variant="outline" />}>
        {trigger}
      </DialogTrigger>
      <DialogContent>
        {/* onSubmit, not a form action: a refused key stays in the box to be corrected. */}
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const value = String(
              new FormData(event.currentTarget).get("value") ?? "",
            );
            setError(null);
            start(async () => {
              const result = await save(ids.orgId, ids.projectId, value);
              if (!result.ok)
                return setError(result.error ?? "Something went wrong");
              setOpen(false);
              toast.success("Connected");
            });
          }}
          className="space-y-4"
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          <Field id="secret-value" label={label} error={error}>
            {(control) => (
              <Input
                {...control}
                name="value"
                type="password"
                autoComplete="off"
                placeholder={placeholder}
                required
              />
            )}
          </Field>
          <a
            href={help}
            target="_blank"
            rel="noreferrer noopener"
            className="inline-flex w-fit items-center gap-1 text-sm font-medium text-primary hover:underline"
          >
            Where do I find this?
            <ExternalLink aria-hidden="true" className="size-3.5" />
            <span className="sr-only">(opens in a new tab)</span>
          </a>
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={pending}>
              {pending ? "Checking…" : "Connect"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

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
      <p className="text-[0.9375rem]">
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
                  className="flex items-center gap-2 text-[0.9375rem]"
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

export function ConnectCards({
  ids,
  providers,
}: {
  ids: Ids;
  providers: Providers;
}) {
  return (
    <div className="grid gap-4 md:grid-cols-3">
      <ProviderCard
        title="Linear"
        body="Create a Linear issue for every finished report, in the team you pick."
        icon={<LinearMark className="size-4" />}
      >
        {providers.linear.oauth && (
          <Redirect ids={ids} provider="linear" label="Connect Linear" />
        )}
        <SecretField
          ids={ids}
          trigger={
            providers.linear.oauth
              ? "Use an API key"
              : "Connect with an API key"
          }
          title="Connect Linear with an API key"
          description="Create a personal API key in Linear under Settings → Security & access. It is encrypted and never shown again."
          label="API key"
          placeholder="lin_api_…"
          help="https://linear.app/settings/account/security"
          save={changes.connectLinearKey}
        />
      </ProviderCard>
      <ProviderCard
        title="GitHub Issues"
        body="Open a GitHub issue in the repository you pick, with your labels."
        icon={<GitHubMark className="size-4" />}
      >
        {providers.github.app && (
          <Redirect ids={ids} provider="github" label="Install GitHub App" />
        )}
        <SecretField
          ids={ids}
          trigger={
            providers.github.app ? "Use a token" : "Connect with a token"
          }
          title="Connect GitHub with a token"
          description="A fine-grained personal access token with Issues: read and write on the repository. It is encrypted and never shown again."
          label="Token"
          placeholder="github_pat_…"
          help="https://github.com/settings/personal-access-tokens/new"
          save={changes.connectGitHubToken}
        />
      </ProviderCard>
      <ProviderCard
        title="Webhook"
        body="Send signed JSON events to your own endpoint. A failed delivery is retried up to 12 times over several hours."
        icon={<Webhook aria-hidden="true" className="size-4" />}
      >
        <NewWebhook ids={ids} events={providers.webhook.events} />
      </ProviderCard>
    </div>
  );
}
