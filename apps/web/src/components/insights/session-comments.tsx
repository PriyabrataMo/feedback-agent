"use client";

import { useId, useRef, useState, useTransition } from "react";
import { AtSign, Clock, Pencil } from "lucide-react";
import { toast } from "sonner";
import { ConfirmButton, textareaClass } from "@/components/app/confirm";
import { RelativeTime } from "@/components/app/relative-time";
import { useHydrated } from "@/components/app/until-hydrated";
import type { Playhead } from "@/components/session-playback";
import { formatTime } from "@/components/session-playback/timeline";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Comment } from "@/lib/insights";
import { atLeast, type Member } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { useApi, useApiIfAny, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

const MAX_BODY = 4000;

const nameOf = (p: { name: string | null; email: string | null }) =>
  p.name || p.email || "Someone";

/** The people named in a comment: those picked from the list whose `@Name` is still in the text. */
function stillNamed(body: string, picked: Member[]) {
  return picked
    .filter((m) => body.includes(`@${nameOf(m)}`))
    .map((m) => m.userId);
}

function MentionPicker({
  members,
  onPick,
  disabled,
}: {
  members: Member[];
  onPick: (m: Member) => void;
  disabled: boolean;
}) {
  if (members.length === 0) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button type="button" variant="ghost" size="sm" disabled={disabled} />
        }
      >
        <AtSign aria-hidden="true" />
        Mention
      </DropdownMenuTrigger>
      <DropdownMenuContent className="max-h-72 min-w-56 overflow-y-auto">
        {members.map((m) => (
          <DropdownMenuItem key={m.userId} onClick={() => onPick(m)}>
            <span className="min-w-0 flex-1 truncate">{nameOf(m)}</span>
            {m.name && (
              <span className="truncate text-sm text-muted-foreground">
                {m.email}
              </span>
            )}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Write or edit a comment: the text, who it names, and (for a new one) whether it is pinned to the playhead. */
function Composer({
  orgId,
  sessionId,
  playhead,
  members,
  editing,
  onDone,
}: {
  orgId: string;
  sessionId: string;
  playhead: Playhead;
  members: Member[];
  editing?: Comment;
  onDone?: () => void;
}) {
  const id = useId();
  const ready = useHydrated();
  const box = useRef<HTMLTextAreaElement>(null);
  const [body, setBody] = useState(editing?.body ?? "");
  const [picked, setPicked] = useState<Member[]>(
    () =>
      editing?.mentions.flatMap(
        (p) => members.find((m) => m.userId === p.userId) ?? [],
      ) ?? [],
  );
  const [pin, setPin] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();
  const at = Math.floor(playhead.currentMs);
  const pinnable = !editing && playhead.canSeek;

  const pick = (m: Member) => {
    const el = box.current;
    const tag = `@${nameOf(m)} `;
    const from = el?.selectionStart ?? body.length;
    const to = el?.selectionEnd ?? body.length;
    const before = body.slice(0, from);
    const glue = before && !/\s$/.test(before) ? " " : "";
    setBody(`${before}${glue}${tag}${body.slice(to)}`);
    setPicked((list) =>
      list.some((p) => p.userId === m.userId) ? list : [...list, m],
    );
    requestAnimationFrame(() => {
      el?.focus();
      const caret = before.length + glue.length + tag.length;
      el?.setSelectionRange(caret, caret);
    });
  };

  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        const text = body.trim();
        if (!text) return setError("Write something first.");
        setError(null);
        const mentions = stillNamed(text, picked);
        start(async () => {
          const result = editing
            ? await changes.updateComment(orgId, sessionId, editing.id, {
                body: text,
                mentions,
              })
            : await changes.createComment(orgId, sessionId, {
                body: text,
                atMs: pinnable && pin ? at : null,
                mentions,
              });
          if (!result.ok) return setError(result.error);
          setBody("");
          setPicked([]);
          onDone?.();
        });
      }}
    >
      <label
        htmlFor={id}
        className={editing ? "sr-only" : "text-sm font-medium"}
      >
        {editing ? "Edit the comment" : "Add a comment"}
      </label>
      <textarea
        ref={box}
        id={id}
        value={body}
        maxLength={MAX_BODY}
        rows={3}
        disabled={!ready || pending}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        placeholder="What did you notice? Use Mention to tell a teammate."
        className={textareaClass}
        onChange={(event) => setBody(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }
        }}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <MentionPicker
          members={members}
          onPick={pick}
          disabled={!ready || pending}
        />
        {pinnable && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={pin}
              onChange={(event) => setPin(event.target.checked)}
              className="size-4 accent-primary"
            />
            At {formatTime(at)}
          </label>
        )}
        <span className="flex-1" />
        {editing && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onDone}
            disabled={pending}
          >
            Cancel
          </Button>
        )}
        <Button type="submit" size="sm" disabled={!ready || pending}>
          {pending ? "Saving…" : editing ? "Save" : "Comment"}
        </Button>
      </div>
    </form>
  );
}

function CommentItem({
  orgId,
  sessionId,
  comment,
  playhead,
  members,
  mine,
  canDelete,
}: {
  orgId: string;
  sessionId: string;
  comment: Comment;
  playhead: Playhead;
  members: Member[];
  mine: boolean;
  canDelete: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const author = nameOf(comment.author);
  return (
    <li className="space-y-1.5 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <span className="font-semibold">{author}</span>
        <span className="text-muted-foreground">
          <RelativeTime iso={comment.createdAt} />
          {comment.editedAt && " · edited"}
        </span>
        {comment.atMs !== null && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 font-mono tabular-nums"
            disabled={!playhead.canSeek}
            aria-label={`Play from ${formatTime(comment.atMs)}`}
            onClick={() => playhead.onJump(comment.atMs ?? 0, false)}
          >
            <Clock aria-hidden="true" className="size-3.5" />
            {formatTime(comment.atMs)}
          </Button>
        )}
        <span className="flex-1" />
        {mine && !editing && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="Edit comment"
            onClick={() => setEditing(true)}
          >
            <Pencil aria-hidden="true" />
          </Button>
        )}
        {canDelete && !editing && (
          <ConfirmButton
            label="Delete"
            variant="ghost"
            title="Delete this comment?"
            body="It is removed for everyone. This cannot be undone."
            confirm="Delete comment"
            done="Comment deleted"
            action={() => changes.deleteComment(orgId, sessionId, comment.id)}
          />
        )}
      </div>
      {editing ? (
        <Composer
          orgId={orgId}
          sessionId={sessionId}
          playhead={playhead}
          members={members}
          editing={comment}
          onDone={() => setEditing(false)}
        />
      ) : (
        <p className="text-body break-words whitespace-pre-wrap">
          {comment.body}
        </p>
      )}
      {!editing && comment.mentions.length > 0 && (
        <p className="text-sm text-muted-foreground">
          Told {comment.mentions.map(nameOf).join(", ")}
        </p>
      )}
    </li>
  );
}

/** The Comments tab of a session: what teammates noted, each pinned to a moment or to the whole recording. */
export function SessionComments({
  orgId,
  sessionId,
  playhead,
}: {
  orgId: string;
  sessionId: string;
  playhead: Playhead;
}) {
  const { me, org } = useOrg(orgId);
  const { comments } = useApi(Q.comments(org.id, sessionId));
  const members = (useApiIfAny(Q.members(org.id))?.members ?? []).filter(
    (m) => m.userId !== me.user.id,
  );
  const canWrite = atLeast(org.role, "member");
  const admin = atLeast(org.role, "admin");
  const ordered = [...comments].sort(
    (a, b) =>
      (a.atMs ?? Number.MAX_SAFE_INTEGER) -
        (b.atMs ?? Number.MAX_SAFE_INTEGER) ||
      a.createdAt.localeCompare(b.createdAt),
  );
  return (
    <div className="space-y-5">
      {ordered.length === 0 ? (
        <p className="text-body text-muted-foreground">
          No comments yet.
          {canWrite && " Pause where something goes wrong and note it here."}
        </p>
      ) : (
        <ol className="divide-y divide-border" aria-label="Comments">
          {ordered.map((c) => (
            <CommentItem
              key={c.id}
              orgId={org.id}
              sessionId={sessionId}
              comment={c}
              playhead={playhead}
              members={members}
              mine={c.author.userId === me.user.id}
              canDelete={c.author.userId === me.user.id || admin}
            />
          ))}
        </ol>
      )}
      {canWrite && (
        <Composer
          orgId={org.id}
          sessionId={sessionId}
          playhead={playhead}
          members={members}
          onDone={() => toast.success("Comment added")}
        />
      )}
    </div>
  );
}
