/** The first sentence of a text, cut at `max` characters with an ellipsis. */
export function firstSentence(text: string | null | undefined, max = 90) {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  const end = clean.search(/[.!?](\s|$)/);
  const sentence = end === -1 ? clean : clean.slice(0, end + 1);
  return sentence.length > max
    ? `${sentence.slice(0, max - 1).trimEnd()}…`
    : sentence;
}

/** What a session is called: its title, else the start of its summary, else a plain name. */
export const titleOf = (session: {
  title?: string | null;
  summary?: string | null;
}) => session.title || firstSentence(session.summary) || "Recorded session";

/** Ended and waiting for its summary, recently enough that one is really on its way (not an old gap). */
export const summarising = (
  session: { summaryStatus?: string | null; endedAt?: string | null },
  now = Date.now(),
) =>
  session.summaryStatus === "pending" &&
  now - Date.parse(session.endedAt ?? "") < 10 * 60_000;
