"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  ROLES,
  atLeast,
  type CreatedInvite,
  type Invite,
  type Member,
  type Role,
} from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { FormError } from "./bits";
import { ConfirmButton, run, selectClass } from "./confirm";
import { CopyButton } from "./copy";
import { Field } from "./field";
import { useFocusError } from "./focus-error";
import { LocalTime } from "./local-time";
import { time, useSort } from "./sort";
import { Form, useHydrated } from "./until-hydrated";

const ROLE_LABEL: Record<Role, string> = {
  viewer: "Viewer",
  member: "Member",
  admin: "Admin",
  owner: "Owner",
};

/** The roles this person may hand out: only an owner can make an owner. */
const grantable = (mine: Role) =>
  ROLES.filter((role) => role !== "owner" || mine === "owner");

function RoleSelect({
  id,
  label,
  value,
  mine,
  disabled,
  onChange,
}: {
  id?: string;
  label: string;
  value: Role;
  mine: Role;
  disabled?: boolean;
  onChange: (role: Role) => void;
}) {
  // Chosen before React attaches, a role would be dropped: the select waits for it.
  const ready = useHydrated();
  return (
    <select
      id={id}
      aria-label={id ? undefined : label}
      className={selectClass}
      value={value}
      disabled={disabled || !ready}
      onChange={(event) => onChange(event.target.value as Role)}
    >
      {grantable(mine).map((role) => (
        <option key={role} value={role}>
          {ROLE_LABEL[role]}
        </option>
      ))}
    </select>
  );
}

export function MembersTable({
  orgId,
  members,
  myId,
  myRole,
}: {
  orgId: string;
  members: Member[];
  myId: string;
  myRole: Role;
}) {
  const [pending, start] = useTransition();
  const manages = atLeast(myRole, "admin");
  const { sorted, head } = useSort(
    members,
    {
      person: (m) => (m.name || m.email).toLowerCase(),
      role: (m) => ROLES.indexOf(m.role),
      joined: (m) => time(m.joinedAt),
    },
    { key: "role", desc: true },
  );

  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            {head("person", "Person", "pl-5")}
            {head("role", "Role")}
            {head("joined", "Joined", "max-xl:hidden")}
            <TableHead className="pr-5">
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {sorted.map((member) => {
            const shown = member.name || member.email;
            const self = member.userId === myId;
            // Admins manage everyone but owners; owners manage everyone.
            const editable =
              manages &&
              !self &&
              (member.role !== "owner" || myRole === "owner");
            return (
              <TableRow key={member.userId}>
                {/* Takes what the other columns leave, so a long name or address truncates instead of
                    pushing them out of the card. */}
                <TableCell className="w-full max-w-0 pl-5">
                  <span className="flex min-w-0 items-center gap-3">
                    <Avatar>
                      {member.pictureUrl && (
                        <AvatarImage
                          src={member.pictureUrl}
                          alt=""
                          referrerPolicy="no-referrer"
                        />
                      )}
                      <AvatarFallback>{shown[0]?.toUpperCase()}</AvatarFallback>
                    </Avatar>
                    <span className="min-w-0">
                      <span
                        className="block truncate font-medium"
                        title={shown}
                      >
                        {shown}
                        {self && (
                          <span className="font-normal text-muted-foreground">
                            {" "}
                            (you)
                          </span>
                        )}
                      </span>
                      {member.name && (
                        <span
                          className="block truncate text-sm text-muted-foreground"
                          title={member.email}
                        >
                          {member.email}
                        </span>
                      )}
                    </span>
                  </span>
                </TableCell>
                <TableCell>
                  {editable ? (
                    <RoleSelect
                      label={`Role of ${shown}`}
                      value={member.role}
                      mine={myRole}
                      disabled={pending}
                      onChange={(role) =>
                        start(async () => {
                          await run(
                            () =>
                              changes.changeRole(orgId, member.userId, role),
                            "Role updated",
                          );
                        })
                      }
                    />
                  ) : (
                    <Badge variant="secondary">{ROLE_LABEL[member.role]}</Badge>
                  )}
                </TableCell>
                <TableCell className="max-xl:hidden">
                  <LocalTime iso={member.joinedAt} dateOnly />
                </TableCell>
                <TableCell className="pr-5 text-right">
                  {editable && (
                    <ConfirmButton
                      label="Remove"
                      title={`Remove ${shown}?`}
                      body="They lose access to this organisation's projects and sessions immediately. You can invite them again later."
                      confirm="Remove member"
                      done="Member removed"
                      action={() => changes.removeMember(orgId, member.userId)}
                    />
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/** What the email is doing, in a word. An accepted invite needs no more email. */
function inviteState(invite: Invite) {
  if (invite.status === "accepted")
    return { label: "Accepted", variant: "default" } as const;
  switch (invite.emailStatus) {
    case "sent":
      return { label: "Sent", variant: "secondary" } as const;
    case "failed":
      return { label: "Failed", variant: "destructive" } as const;
    case "queued":
      return { label: "Sending…", variant: "outline" } as const;
    default:
      return { label: "Link only", variant: "outline" } as const;
  }
}

function ResendButton({
  orgId,
  invite,
  onSent,
}: {
  orgId: string;
  invite: Invite;
  onSent: (invite: CreatedInvite) => void;
}) {
  const [pending, start] = useTransition();
  const retry = invite.emailStatus === "failed";
  return (
    <Button
      variant="ghost"
      size="sm"
      disabled={pending}
      aria-label={`${retry ? "Retry" : "Resend"} the invite to ${invite.email}`}
      onClick={() =>
        start(async () => {
          const result = await run(
            () => changes.resendInvite(orgId, invite.id),
            `Invitation queued for ${invite.email}`,
          );
          if (result?.ok) onSent(result.data);
        })
      }
    >
      {pending ? "Sending…" : retry ? "Retry" : "Resend"}
    </Button>
  );
}

/**
 * The link of an invite whose confirmation is gone. Showbug keeps only a hash of a link, so this replaces the
 * invite with a new link (no email, no send limit) and the earlier link stops working; the dialog says so first.
 */
function CopyLinkButton({
  orgId,
  invite,
  onRenewed,
}: {
  orgId: string;
  invite: Invite;
  onRenewed: (invite: CreatedInvite) => string;
}) {
  return (
    <ConfirmButton
      variant="ghost"
      label={
        <>
          Copy link<span className="sr-only"> for {invite.email}</span>
        </>
      }
      title="Make a new link for this invite?"
      body={`Showbug keeps no copy of an invite link, so this makes a new one. The link emailed to ${invite.email} stops working, and an email not sent yet is dropped.`}
      confirm="Make new link"
      action={async () => {
        const result = await changes.renewInviteLink(orgId, invite.id);
        if (result.ok) {
          const url = onRenewed(result.data);
          // Copied at once where the browser allows it; the link is on the page either way.
          navigator.clipboard.writeText(url).then(
            () => toast.success("New link copied"),
            () => {},
          );
        }
        return result;
      }}
    />
  );
}

export function InvitePanel({
  orgId,
  invites,
  myRole,
}: {
  orgId: string;
  invites: Invite[];
  myRole: Role;
}) {
  const [pending, start] = useTransition();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [error, setError] = useState<{ code?: string; message: string } | null>(
    null,
  );
  const [link, setLink] = useState<{
    email: string;
    url: string;
    renewed: boolean;
  } | null>(null);
  const emailError = ["invalid_email", "already_member"].includes(
    error?.code ?? "",
  )
    ? error!.message
    : null;
  const roleError = error?.code === "invalid_role" ? error.message : null;
  const form = useFocusError(error);

  // The link is the fallback for an email that does not arrive. Built from where this dashboard is
  // open, so it works wherever it is hosted.
  function showLink(invite: CreatedInvite, renewed = false) {
    const url = `${window.location.origin}/invite/${invite.token}`;
    setLink({ email: invite.email, url, renewed });
    return url;
  }

  function submit() {
    setError(null);
    start(async () => {
      const result = await changes.createInvite(orgId, email.trim(), role);
      if (!result.ok) {
        setError({ code: result.code, message: result.error });
        return;
      }
      showLink(result.data);
      setEmail("");
    });
  }

  return (
    <div className="space-y-5">
      <Form
        ref={form}
        action={submit}
        className="flex flex-wrap items-start gap-2"
      >
        <Field id="invite-email" label="Email" error={emailError}>
          {(control) => (
            <Input
              {...control}
              type="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="teammate@example.com"
              className="w-64 max-w-full"
            />
          )}
        </Field>
        <Field id="invite-role" label="Role" error={roleError}>
          {(control) => (
            <RoleSelect
              id={control.id}
              label="Role"
              value={role}
              mine={myRole}
              onChange={setRole}
            />
          )}
        </Field>
        <Button type="submit" disabled={pending} className="mt-6">
          {pending ? "Sending…" : "Send invite"}
        </Button>
      </Form>
      <FormError message={emailError || roleError ? null : error?.message} />

      {link && (
        <div
          role="status"
          className="space-y-2 rounded-md border-l-4 border-l-primary bg-accent p-4"
        >
          {link.renewed ? (
            <p className="text-body">
              New link for <strong>{link.email}</strong>. The earlier links, the
              emailed one too, no longer work. It works once, for that address
              only.
            </p>
          ) : (
            // Queued, not sent: the email goes out a moment later, and the list below says how that went.
            <p className="text-body">
              Invitation queued for <strong>{link.email}</strong>. It works
              once, for that address only, and expires in 7 days.
            </p>
          )}
          <p className="text-sm text-muted-foreground">
            Not arrived? Copy the link and send it yourself. It is shown only
            now; Copy link in the list makes a new one.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="sb-code min-w-0 flex-1 truncate">{link.url}</code>
            <CopyButton value={link.url} label="Copy link" />
          </div>
        </div>
      )}

      {invites.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-border">
          <h3 className="border-b border-border bg-muted/40 px-3 py-2 text-body font-semibold">
            Invites ({invites.length})
          </h3>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Invited</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="max-xl:hidden">Expires</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {invites.map((invite) => {
                const state = inviteState(invite);
                const open = invite.status === "pending";
                return (
                  <TableRow key={invite.id}>
                    <TableCell
                      className="w-full max-w-0 truncate"
                      title={invite.email}
                    >
                      {invite.email}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary">
                        {ROLE_LABEL[invite.role]}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant={state.variant}>{state.label}</Badge>
                    </TableCell>
                    <TableCell className="max-xl:hidden">
                      {open ? (
                        <LocalTime iso={invite.expiresAt} dateOnly />
                      ) : (
                        "—"
                      )}
                    </TableCell>
                    <TableCell className="text-right">
                      {open && (
                        <span className="inline-flex items-center gap-1">
                          <ResendButton
                            orgId={orgId}
                            invite={invite}
                            onSent={showLink}
                          />
                          {/* Only an owner may hand out an owner's invite, as only an owner may send one. */}
                          {(invite.role !== "owner" || myRole === "owner") && (
                            <CopyLinkButton
                              orgId={orgId}
                              invite={invite}
                              onRenewed={(renewed) => showLink(renewed, true)}
                            />
                          )}
                          <ConfirmButton
                            label="Revoke"
                            title="Revoke this invite?"
                            body={`The link sent to ${invite.email} stops working.`}
                            confirm="Revoke invite"
                            done="Invite revoked"
                            action={() =>
                              changes.revokeInvite(orgId, invite.id)
                            }
                          />
                        </span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
