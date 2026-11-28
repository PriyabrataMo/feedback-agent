/** What a visitor is told when the API refuses to start a session: by the `error` code it answered with, else by status. */
const BY_CODE: Record<string, string> = {
  ip_limited:
    "You've started several reports from this network recently. Please try again later.",
  org_daily_limit:
    "Reporting is unavailable for today on this site. Please try again tomorrow.",
  capacity: "Reporting is at capacity right now. Please try again later.",
};

export function refusalMessage(status?: number, code?: string): string {
  return (
    (code && BY_CODE[code]) ||
    (status === 429
      ? "Too many reports right now. Try again in a few minutes."
      : status === 401
        ? "Reporting is turned off on this site right now."
        : "Please try again.")
  );
}
