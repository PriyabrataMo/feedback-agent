/**
 * Where a report is in the team's workflow, and how urgent it is. The words are the API's (apps/api, app/sessions.py);
 * a session from before triage existed has none of these and reads as `new`, unassigned, with no priority.
 */
export const TRIAGE_STATES = [
  "new",
  "triaged",
  "in_progress",
  "resolved",
  "ignored",
] as const;
export type Triage = (typeof TRIAGE_STATES)[number];

export const TRIAGE_LABEL: Record<Triage, string> = {
  new: "New",
  triaged: "Triaged",
  in_progress: "In progress",
  resolved: "Resolved",
  ignored: "Ignored",
};

/** Most urgent first. */
export const PRIORITIES = ["urgent", "high", "medium", "low"] as const;
export type Priority = (typeof PRIORITIES)[number];

export const PRIORITY_LABEL: Record<Priority, string> = {
  urgent: "Urgent",
  high: "High",
  medium: "Medium",
  low: "Low",
};

/** What a session's triage looks like once the missing fields are read as their defaults. */
export type TriageFields = {
  triage?: Triage | null;
  assigneeId?: string | null;
  priority?: Priority | null;
};

export const triageOf = (s: TriageFields): Triage => s.triage ?? "new";

/** A report nobody still has to look at. */
export const isClosed = (s: TriageFields) =>
  triageOf(s) === "resolved" || triageOf(s) === "ignored";
