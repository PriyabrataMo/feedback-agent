"use client";

import { useTransition } from "react";
import { toast } from "sonner";
import { PageHeader, Section } from "@/components/app/bits";
import { useHydrated } from "@/components/app/until-hydrated";
import { NOTIFICATION_SWITCHES, type NotificationSwitch } from "@/lib/insights";
import { atLeast } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

const TEXT: Record<NotificationSwitch, { label: string; body: string }> = {
  newReport: {
    label: "Every new report",
    body: "An email for each report once its summary is written.",
  },
  highSeverity: {
    label: "High and critical reports",
    body: "An email when a report is rated high or critical, even with the one above off.",
  },
  failingDeliveries: {
    label: "Integrations that stop delivering",
    body: "Owners and admins only: an email when Linear, GitHub, Slack or a webhook gives up on a report, at most once a day each.",
  },
  mentions: {
    label: "Mentions in comments",
    body: "An email when someone @mentions you on a session, with a link to the moment.",
  },
};

function Toggle({
  orgId,
  name,
  on,
  disabled,
}: {
  orgId: string;
  name: NotificationSwitch;
  on: boolean;
  disabled: boolean;
}) {
  const [pending, start] = useTransition();
  const id = `notify-${name}`;
  return (
    <li className="flex items-start justify-between gap-4 py-4 first:pt-0 last:pb-0">
      <div className="min-w-0 space-y-0.5">
        <label htmlFor={id} className="font-medium">
          {TEXT[name].label}
        </label>
        <p id={`${id}-hint`} className="text-body text-muted-foreground">
          {TEXT[name].body}
        </p>
      </div>
      <input
        id={id}
        type="checkbox"
        role="switch"
        aria-describedby={`${id}-hint`}
        checked={on}
        disabled={disabled || pending}
        className="peer mt-1 h-5 w-9 shrink-0 cursor-pointer appearance-none rounded-full bg-muted-foreground/40 transition-colors outline-none before:block before:size-4 before:translate-x-0.5 before:translate-y-0.5 before:rounded-full before:bg-background before:transition-transform checked:bg-primary checked:before:translate-x-[1.125rem] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
        onChange={(event) => {
          const next = event.target.checked;
          start(async () => {
            const result = await changes.setNotification(orgId, name, next);
            if (!result.ok) toast.error(result.error);
          });
        }}
      />
    </li>
  );
}

export function NotificationsView({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  const prefs = useApi(Q.notificationPrefs(org.id));
  const ready = useHydrated();
  const admin = atLeast(org.role, "admin");
  return (
    <>
      <PageHeader
        title="Notifications"
        description={`The emails ${org.name} sends you, at ${prefs.email}. Each member chooses their own.`}
      />
      <Section title="Email me about">
        <ul className="divide-y divide-border">
          {NOTIFICATION_SWITCHES.filter(
            (name) => admin || name !== "failingDeliveries",
          ).map((name) => (
            <Toggle
              key={name}
              orgId={org.id}
              name={name}
              on={prefs.preferences[name]}
              disabled={!ready}
            />
          ))}
        </ul>
      </Section>
    </>
  );
}
