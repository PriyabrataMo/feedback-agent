const NOUN: Record<string, string> = {
  org: "Organisation",
  api_token: "API token",
  sdk_key: "SDK key",
};

/**
 * Who an event says made the change: a person (by name while they are still a member), the operator, or the system
 * (the worker's own jobs, such as retention deleting old sessions).
 */
export function actorLabel(
  actor: { type: string; id: string } | null,
  people: ReadonlyMap<string, string>,
): string {
  if (actor?.type === "user") return people.get(actor.id) ?? "Former member";
  return actor?.type === "operator" ? "Operator" : "System";
}

/** "project.updated" becomes "Project updated", "member.role_changed" "Member role changed". */
export function describeAction(code: string): string {
  const [what = "", ...rest] = code.split(".");
  const noun = NOUN[what] ?? what.replace(/_/g, " ");
  const text = [noun, ...rest.map((part) => part.replace(/_/g, " "))].join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
