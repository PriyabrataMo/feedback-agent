/** What a delivery failure means, in words. The raw text stays available as a tooltip. */
export function friendlyError(raw: string | null | undefined): string {
  const text = (raw ?? "").trim();
  if (!text) return "";
  if (/webhook request failed: \w*(Timeout|ReadError|WriteError)/i.test(text))
    return "The endpoint did not answer in time.";
  if (
    /webhook request failed: \w*(Connect|Connection|Protocol|Network)/i.test(
      text,
    )
  )
    return "Showbug could not reach the endpoint.";
  if (/webhook request failed/i.test(text))
    return "The request to the endpoint failed.";
  const http = /webhook returned HTTP (\d{3})/i.exec(text);
  if (http) return `The endpoint answered with an error (HTTP ${http[1]}).`;
  const slack = /slack returned HTTP (\d{3})(?: \(([a-z_]+)\))?/i.exec(text);
  if (slack?.[2] === "no_service" || slack?.[2] === "channel_is_archived")
    return "Slack no longer accepts this webhook: add the channel again with a new URL.";
  if (slack) return `Slack answered with an error (HTTP ${slack[1]}).`;
  if (/slack request failed/i.test(text))
    return "Showbug could not reach Slack.";
  if (/below the minimum severity/i.test(text))
    return "Not posted: below this channel's minimum severity.";
  if (/not connected to an account/i.test(text))
    return "This destination has no connection. Remove it and add it again.";
  if (/connection needs to be reconnected/i.test(text))
    return "The connection needs to be reconnected in Settings → Integrations.";
  if (/destination is not connected/i.test(text))
    return "This destination is not connected. Reconnect it.";
  if (/the session no longer exists/i.test(text))
    return "The session was deleted before this was sent.";
  return text;
}

/** A destination's "last error" is news only if nothing has gone through since. */
export function lastErrorIsCurrent(health: {
  lastError: string | null;
  lastErrorAt: string | null;
  lastOkAt: string | null;
}): boolean {
  if (!health.lastError) return false;
  if (!health.lastOkAt) return true;
  return Date.parse(health.lastErrorAt ?? "") > Date.parse(health.lastOkAt);
}
