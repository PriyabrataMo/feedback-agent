"use client";

import { useState, useTransition } from "react";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  type Invite,
  type Member,
  type Role,
} from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { FormError } from "./bits";
import { ConfirmButton, run, selectClass } from "./confirm";
import { CopyButton } from "./copy";
import { LocalTime } from "./local-time";
import { time, useSort } from "./sort";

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
  return (
    <select
      id={id}
      aria-label={id ? undefined : label}
      className={selectClass}
      value={value}
      disabled={disabled}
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
            {head("joined", "Joined")}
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
                <TableCell className="pl-5">
                  <span className="flex items-center gap-3">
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
                      <span className="block truncate font-medium">
                        {shown}
                        {self && (
                          <span className="font-normal text-muted-foreground">
                            {" "}
                            (you)
                          </span>
                        )}
                      </span>
                      {member.name && (
                        <span className="block truncate text-sm text-muted-foreground">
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
                <TableCell>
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
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState<{ email: string; url: string } | null>(null);

  function submit() {
    setError(null);
    start(async () => {
      const result = await changes.createInvite(orgId, email.trim(), role);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      // Built from where this dashboard is open, so the link works wherever it is hosted.
      setLink({
        email: result.data.email,
        url: `${window.location.origin}/invite/${result.data.token}`,
      });
      setEmail("");
    });
  }

  return (
    <div className="space-y-5">
      <form action={submit} className="flex flex-wrap items-end gap-2">
        <div className="space-y-1.5">
          <Label htmlFor="invite-email">Email</Label>
          <Input
            id="invite-email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="teammate@example.com"
            className="w-64"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="invite-role">Role</Label>
          <RoleSelect
            id="invite-role"
            label="Role"
            value={role}
            mine={myRole}
            onChange={setRole}
          />
        </div>
        <Button type="submit" disabled={pending}>
          {pending ? "Creating…" : "Create invite link"}
        </Button>
      </form>
      <FormError message={error} />

      {link && (
        <div
          role="status"
          className="space-y-2 rounded-md border-l-4 border-l-primary bg-accent p-4"
        >
          <p className="text-[0.9375rem]">
            Send this link to <strong>{link.email}</strong>. It works once, for
            that address only, and expires in 7 days. It is shown only now.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="sb-code min-w-0 flex-1 truncate">{link.url}</code>
            <CopyButton value={link.url} label="Copy link" />
          </div>
        </div>
      )}

      {invites.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-border">
          <h3 className="border-b border-border bg-muted/40 px-3 py-2 text-[0.9375rem] font-semibold">
            Pending invites ({invites.length})
          </h3>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Invited</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Expires</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {invites.map((invite) => (
                <TableRow key={invite.id}>
                  <TableCell>{invite.email}</TableCell>
                  <TableCell>
                    <Badge variant="secondary">{ROLE_LABEL[invite.role]}</Badge>
                  </TableCell>
                  <TableCell>
                    <LocalTime iso={invite.expiresAt} dateOnly />
                  </TableCell>
                  <TableCell className="text-right">
                    <ConfirmButton
                      label="Revoke"
                      title="Revoke this invite?"
                      body={`The link sent to ${invite.email} stops working.`}
                      confirm="Revoke invite"
                      done="Invite revoked"
                      action={() => changes.revokeInvite(orgId, invite.id)}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
