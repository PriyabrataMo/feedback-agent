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

/** What the list can narrow to: a state, or `open` for the three that still need someone. */
export const TRIAGE_FILTERS = [...TRIAGE_STATES, "open"] as const;
export type TriageFilter = (typeof TRIAGE_FILTERS)[number];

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

/** The digit keys of the session page's shortcuts: 1 to 5 set the state, in this order. */
export const stateForKey = (key: string): Triage | undefined =>
  TRIAGE_STATES[Number(key) - 1];
