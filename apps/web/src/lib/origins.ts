const SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i;
const LOCAL = /^(localhost|127\.0\.0\.1|[^/:?#]+\.localhost)(?=[:/?#]|$)/i;

/**
 * An allowed origin as the API wants it (scheme://host[:port]) from what a person typed: a missing scheme is
 * added (http for localhost, https for the rest), a path, query or fragment is dropped, the host is lower-cased.
 * What is still not an origin (a wildcard, ftp://, credentials) is returned as typed, for the API to refuse.
 */
export function normalizeOrigin(raw: string): {
  origin: string;
  note: string | null;
} {
  const input = raw.trim();
  const typed = { origin: input, note: null };
  let url: URL;
  try {
    url = new URL(
      SCHEME.test(input)
        ? input
        : `${LOCAL.test(input) ? "http" : "https"}://${input}`,
    );
  } catch {
    return typed;
  }
  // Only a host the API can store: letters, digits, dots, hyphens, underscores (no wildcard, no [::1]).
  if (!/^https?:$/.test(url.protocol) || url.username || url.password)
    return typed;
  if (!/^[a-z0-9_.-]+$/i.test(url.hostname)) return typed;
  const dropped = url.pathname !== "/" || url.search !== "" || url.hash !== "";
  const origin = url.origin;
  if (origin === input.replace(/\/+$/, "")) return { origin, note: null };
  return {
    origin,
    note: `${input} was saved as ${origin}${dropped ? " (path removed)" : ""}.`,
  };
}

/** One origin per line, space or comma; each normalised, blanks and repeats dropped. */
export function normalizeOrigins(text: string): {
  origins: string[];
  notes: string[];
} {
  const origins: string[] = [];
  const notes: string[] = [];
  for (const part of text.split(/[\s,]+/).filter(Boolean)) {
    const { origin, note } = normalizeOrigin(part);
    if (note) notes.push(note);
    if (!origins.includes(origin)) origins.push(origin);
  }
  return { origins, notes };
}
