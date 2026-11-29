"use client";

import { useState, useTransition } from "react";
import { CircleCheck, CircleX, TriangleAlert } from "lucide-react";
import { approveSignIn, denySignIn } from "@/app/device/actions";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import type { DeviceRequest } from "@/lib/platform";
import { AuthCard } from "./auth-card";
import { FormError } from "./bits";
import { selectClass } from "./confirm";
import { LinkButton } from "./link-button";
import { Form } from "./until-hydrated";

/** What a person is told once a request is decided: by them just now, or earlier (the page was reloaded). */
export function Outcome({ state }: { state: "approved" | "denied" }) {
  const approved = state === "approved";
  return (
    <AuthCard
      title={approved ? "Approved" : "Request denied"}
      description={
        approved
          ? "Return to your terminal. It finishes signing in on its own."
          : "Nothing was shared with the tool. You can close this tab."
      }
    >
      <div role="status" className="flex justify-center">
        {approved ? (
          <CircleCheck
            aria-hidden="true"
            className="size-12 text-lz-green-fg"
          />
        ) : (
          <CircleX aria-hidden="true" className="size-12 text-lz-red-fg" />
        )}
        <span className="sr-only">
          {approved ? "Sign-in approved" : "Sign-in denied"}
        </span>
      </div>
      <LinkButton variant="outline" className="h-10 w-full" href="/dashboard">
        Go to the dashboard
      </LinkButton>
    </AuthCard>
  );
}

const resourceOf = (scope: string) => scope.split(":")[0];

/**
 * A terminal's request, for a signed-in owner or admin to approve or deny. It says who is asking, what they
 * would get (the API's own words for each permission) and for which organisation, and shows the short code so
 * the person can check it matches their terminal: a code someone else read out would match nothing of theirs.
 */
export function DeviceApproval({
  request,
  email,
}: {
  request: DeviceRequest;
  email: string;
}) {
  const [orgId, setOrgId] = useState(request.orgs[0]?.id ?? "");
  const [outcome, setOutcome] = useState<"approved" | "denied" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"approve" | "deny" | null>(null);
  const [pending, start] = useTransition();

  if (outcome) return <Outcome state={outcome} />;

  const org = request.orgs.find((o) => o.id === orgId);
  const writes = request.scopes.filter((s) => s.name.endsWith(":write"));
  // A write always includes the read of the same thing, so listing both says it twice.
  const changed = new Set(writes.map((s) => resourceOf(s.name)));
  const reads = request.scopes.filter(
    (s) => s.name.endsWith(":read") && !changed.has(resourceOf(s.name)),
  );

  const decide = (verb: "approve" | "deny") =>
    start(async () => {
      setError(null);
      setBusy(verb);
      const result =
        verb === "approve"
          ? await approveSignIn(request.userCode, orgId)
          : await denySignIn(request.userCode);
      if (result.ok) setOutcome(result.data.status);
      else setError(result.error);
      setBusy(null);
    });

  return (
    <AuthCard
      title="Approve sign-in?"
      description={
        <>
          <strong>{request.clientName ?? "A command-line tool"}</strong> is
          asking to use Showbug as <strong>{email}</strong>.
        </>
      }
    >
      <div className="rounded-md border border-border bg-muted/50 px-4 py-3 text-center">
        <p className="text-caption text-muted-foreground">
          Check that this code matches your terminal
        </p>
        <p className="mt-1 font-mono text-2xl font-semibold tracking-widest">
          {request.userCode}
        </p>
      </div>

      <Form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          decide("approve");
        }}
      >
        <div className="space-y-1.5">
          {request.orgs.length > 1 ? (
            <>
              <Label htmlFor="device-org">Organisation</Label>
              <select
                id="device-org"
                className={`${selectClass} w-full`}
                value={orgId}
                onChange={(event) => setOrgId(event.target.value)}
              >
                {request.orgs.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name} ({o.role})
                  </option>
                ))}
              </select>
            </>
          ) : (
            // Nothing to choose: said, not a control (a label needs something to label).
            <>
              <p className="text-label font-semibold">Organisation</p>
              <p className="rounded-lg border border-input bg-muted/40 px-2.5 py-2 text-body">
                {org?.name}{" "}
                <span className="text-muted-foreground">({org?.role})</span>
              </p>
            </>
          )}
        </div>

        <div className="space-y-3">
          <h2 className="text-sm font-semibold">What it will be able to do</h2>
          {writes.length > 0 && (
            <div
              role="note"
              className="space-y-1.5 rounded-md bg-lz-yellow p-3 text-lz-yellow-fg"
            >
              <p className="flex items-center gap-1.5 text-sm font-semibold">
                <TriangleAlert aria-hidden="true" className="size-4" />
                Change things in this organisation
              </p>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {writes.map((s) => (
                  <li key={s.name}>{s.description}</li>
                ))}
              </ul>
            </div>
          )}
          {writes.length === 0 && (
            <p className="text-sm font-medium">
              Read-only: it cannot change anything.
            </p>
          )}
          {reads.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-sm text-muted-foreground">
                {writes.length > 0 ? "And view" : "It can view"}
              </p>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {reads.map((s) => (
                  <li key={s.name}>{s.description}</li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-caption text-muted-foreground">
            The token it receives expires after {request.expiresInDays} days.
            You can revoke it at any time in Settings → API tokens. Only approve
            if you started this from your own terminal.
          </p>
        </div>

        <FormError message={error} />
        <div className="grid grid-cols-2 gap-2">
          <Button
            type="button"
            variant="outline"
            className="h-10"
            disabled={pending}
            onClick={() => decide("deny")}
          >
            {busy === "deny" ? "Denying…" : "Deny"}
          </Button>
          <Button type="submit" className="h-10" disabled={pending}>
            {busy === "approve" ? "Approving…" : "Approve"}
          </Button>
        </div>
      </Form>
    </AuthCard>
  );
}
