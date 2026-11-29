/**
 * The SDK's own traffic (API calls, chunk uploads, the agent handshake) stays out of the customer's diagnostics.
 * The collector asks about each address as the browser resolved it (lower-case host, no default port), so data-api
 * and every marked address are compared in that same form: a data-api written "https://API.example.com:443" is
 * the API the browser calls "https://api.example.com". `page` resolves a relative data-api, as fetch would.
 */
export function ownRequests(apiBase: string, page: string = location.href) {
  const parse = (url: string) => {
    try {
      return new URL(url, page);
    } catch {
      return null;
    }
  };
  const api = `${(parse(apiBase)?.href ?? apiBase).replace(/\/$/, "")}/api/v1`;
  /** Origin and path: the query (a signature, say) and the hash do not change which address it is. */
  const key = (url: string) => {
    const u = parse(url);
    if (!u) return url.split("?")[0];
    u.search = u.hash = "";
    return u.href;
  };
  const marked = new Set<string>();
  return {
    /** The context collector's predicate: `url` is the absolute address the page requested, as resolved. */
    isOwn: (url: string) => url.startsWith(api) || marked.has(key(url)),
    /** The session marks each address it is about to request that is not under the API's /api/v1. */
    markOwn: (url: string) => {
      marked.add(key(url));
    },
  };
}
