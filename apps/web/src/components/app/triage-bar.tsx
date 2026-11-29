"use client";

import { useState } from "react";
import { toast } from "sonner";
import { ChevronDown } from "lucide-react";
import { useOneKeyShortcuts, useOneKeys } from "@/components/app/keys";
import {
  Assignee,
  PRIORITY_OPTIONS,
  PriorityLabel,
  Picker,
  STATE_OPTIONS,
  TriageState,
  assigneeName,
  assigneeOptions,
  priorityLabel,
  triageDone,
} from "@/components/app/triage";
import { useHydrated } from "@/components/app/until-hydrated";
import { Button } from "@/components/ui/button";
import { atLeast, type Session, type TriagePatch } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import { TRIAGE_LABEL, stateForKey, triageOf } from "@/lib/triage";

type Menu = "state" | "priority" | "assignee";

/**
 * Where a session stands, how urgent it is and who has it, under the page title. Members change them with the three
 * menus or the keyboard (1 to 5 the state, s, p and a open the menus, i takes it, e resolves it); a viewer reads them.
 */
export function TriageBar({
  orgId,
  session,
}: {
  orgId: string;
  session: Session;
}) {
  const { me, org } = useOrg(orgId);
  const { members } = useApi(Q.members(orgId));
  const ready = useHydrated();
  const oneKey = useOneKeyShortcuts();
  const canEdit = atLeast(org.role, "member");
  const [menu, setMenu] = useState<Menu | null>(null);
  const state = triageOf(session);
  const priority = session.priority ?? null;
  const assignee = session.assigneeId ?? null;
  const mine = assignee === me.user.id;

  async function set(fields: TriagePatch) {
    const result = await changes.updateSession(orgId, session.id, fields);
    if (result.ok) toast.success(triageDone(fields, members));
    else toast.error(result.error);
  }

  useOneKeys(
    {
      ...Object.fromEntries(
        ["1", "2", "3", "4", "5"].map((key) => [
          key,
          () => void set({ triage: stateForKey(key)! }),
        ]),
      ),
      s: () => setMenu("state"),
      p: () => setMenu("priority"),
      a: () => setMenu("assignee"),
      i: () => (mine ? false : void set({ assigneeId: me.user.id })),
      e: () => void set({ triage: "resolved" }),
    },
    canEdit && ready,
  );

  if (!canEdit) {
    return (
      <dl
        aria-label="Triage"
        className="flex flex-wrap items-center gap-x-5 gap-y-2 text-body"
      >
        {[
          ["State", <TriageState key="s" state={state} />],
          ["Priority", <PriorityLabel key="p" priority={priority} />],
          ["Assignee", <Assignee key="a" members={members} id={assignee} />],
        ].map(([label, value]) => (
          <div key={label as string} className="flex items-center gap-2">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    );
  }

  const keys = (k: string) => (oneKey ? k : undefined);
  const trigger = (name: string, k: string) => (
    <Button
      variant="outline"
      size="sm"
      disabled={!ready}
      aria-label={name}
      aria-keyshortcuts={keys(k)}
      className="max-w-60"
    />
  );
  const open = (which: Menu) => ({
    open: menu === which,
    onOpenChange: (o: boolean) => setMenu(o ? which : null),
  });

  return (
    <div
      role="group"
      aria-label="Triage"
      className="flex flex-wrap items-center gap-2"
    >
      <Picker
        label="State"
        options={STATE_OPTIONS}
        current={state}
        onPick={(triage) => void set({ triage })}
        trigger={trigger(`State: ${TRIAGE_LABEL[state]}`, "s")}
        {...open("state")}
      >
        <TriageState state={state} />
        <ChevronDown aria-hidden="true" />
      </Picker>
      <Picker
        label="Priority"
        options={PRIORITY_OPTIONS}
        current={priority}
        onPick={(p) => void set({ priority: p })}
        trigger={trigger(`Priority: ${priorityLabel(priority)}`, "p")}
        {...open("priority")}
      >
        <PriorityLabel priority={priority} />
        <ChevronDown aria-hidden="true" />
      </Picker>
      <Picker
        label="Assignee"
        options={assigneeOptions(members, me.user.id)}
        current={assignee}
        onPick={(id) => void set({ assigneeId: id })}
        trigger={trigger(`Assignee: ${assigneeName(members, assignee)}`, "a")}
        {...open("assignee")}
      >
        <Assignee members={members} id={assignee} />
        <ChevronDown aria-hidden="true" />
      </Picker>
      {!mine && (
        <Button
          variant="ghost"
          size="sm"
          disabled={!ready}
          aria-keyshortcuts={keys("i")}
          onClick={() => void set({ assigneeId: me.user.id })}
        >
          Assign to me
        </Button>
      )}
      {state !== "resolved" && (
        <Button
          variant="ghost"
          size="sm"
          disabled={!ready}
          aria-keyshortcuts={keys("e")}
          onClick={() => void set({ triage: "resolved" })}
        >
          Resolve
        </Button>
      )}
      {oneKey && (
        <p className="text-caption text-muted-foreground max-sm:hidden">
          Press <kbd className="font-mono">?</kbd> for shortcuts
        </p>
      )}
    </div>
  );
}
