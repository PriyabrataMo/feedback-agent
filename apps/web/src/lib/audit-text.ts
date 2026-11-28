const NOUN: Record<string, string> = {
  org: "Organisation",
  api_token: "API token",
  sdk_key: "SDK key",
};

/** "project.updated" becomes "Project updated", "member.role_changed" "Member role changed". */
export function describeAction(code: string): string {
  const [what = "", ...rest] = code.split(".");
  const noun = NOUN[what] ?? what.replace(/_/g, " ");
  const text = [noun, ...rest.map((part) => part.replace(/_/g, " "))].join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
