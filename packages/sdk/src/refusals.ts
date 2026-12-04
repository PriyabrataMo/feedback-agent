/** What a visitor is told when the API refuses to start a session: by the `error` code it answered with, else by status. */
const BY_CODE: Record<string, string> = {
  ip_limited:
    "You've started several reports from this network recently. Please try again later.",
  org_daily_limit:
    "Reporting is unavailable for today on this site. Please try again tomorrow.",
  capacity: "Reporting is at capacity right now. Please try again later.",
  demo_busy: "The demo is busy right now. Please try again later.",
  challenge_failed: "Please complete the check on the page, then try again.",
  origin_not_allowed:
    "This site isn't allowed to send reports. The site owner can add it in Showbug.",
};

/**
 * No answer at all. A site that no project allows is stopped by the browser before the API can say why (the
 * preflight is refused), so it looks like this, and so does a connection that is down. Retrying only helps the latter.
 */
const NO_ANSWER =
  "We couldn't reach Showbug from this page. Check your connection. If you run this site, make sure it is allowed in Showbug.";

export function refusalMessage(status?: number, code?: string): string {
  return (
    (code && BY_CODE[code]) ||
    (status === undefined
      ? NO_ANSWER
      : status === 429
        ? "Too many reports right now. Try again in a few minutes."
        : status === 401
          ? "Reporting is turned off on this site right now."
          : "Please try again.")
  );
}
