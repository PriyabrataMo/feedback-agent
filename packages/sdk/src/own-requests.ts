/** The SDK's own traffic (API calls, chunk uploads, the agent handshake) stays out of the customer's diagnostics. */
export function ownRequests(apiBase: string) {
  const marked = new Set<string>();
  return {
    /** The context collector's predicate: `url` is the absolute address the page requested. */
    isOwn: (url: string) =>
      url.startsWith(apiBase + "/api/v1") || marked.has(url.split("?")[0]),
    /** The session marks each address it is about to request that is not under the API's /api/v1. */
    markOwn: (url: string) => {
      marked.add(url.split("?")[0]);
    },
  };
}
