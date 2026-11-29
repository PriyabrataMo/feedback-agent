import { rand } from "./api";
import { GITHUB_PORT, LINEAR_PORT } from "./env";

export type FakeIssue = {
  id: string;
  key: string;
  title: string;
  body: string;
  labels: string[];
  target: string;
  closed: boolean;
};

const base = (kind: "linear" | "github") =>
  `http://127.0.0.1:${kind === "linear" ? LINEAR_PORT : GITHUB_PORT}`;

/**
 * Credentials only this test uses, and what the fake provider (scripts/providers.ts) did with them. The name
 * is the workspace or the user the connection will say it is connected as.
 */
export function provider(kind: "linear" | "github", tag = "") {
  const name = `${kind === "linear" ? "acme" : "octo"}-${tag}${rand()}`;
  const credential = `${kind === "linear" ? "lin_api_" : "github_pat_"}${name}`;
  return {
    name,
    credential,
    /** A credential the provider refuses. */
    revoked: `${credential}-revoked`,
    async issues(): Promise<FakeIssue[]> {
      const res = await fetch(
        `${base(kind)}/__issues?credential=${credential}`,
      );
      return res.json();
    },
    /**
     * The next `times` issue creations are refused with `status`. It says to try again in `retryAfter` seconds
     * (one by default; null says nothing).
     */
    async fail(
      status: number,
      times = 1,
      retryAfter: string | null = "1",
      message?: string,
    ) {
      await fetch(`${base(kind)}/__fail`, {
        method: "POST",
        body: JSON.stringify({
          credential,
          status,
          times,
          retryAfter,
          message,
        }),
      });
    },
    /** GitHub App: the code on the setup redirect for this account's installation `id`. */
    installCode: (id: string) => `code_${name}~${id}`,
    /** GitHub App: how many installation tokens were minted for it, and which App id signed the requests. */
    async installation(
      id: string,
    ): Promise<{ login: string; mints: number; appIds: string[] }> {
      const res = await fetch(`${base(kind)}/__app?installation=${id}`);
      return res.json();
    },
    /** Linear OAuth: the code the authorize step hands back (the workspace it grants is this test's). */
    code: `code_${name}`,
    /** The workspace's current access token has run out: the provider refuses it until it is refreshed. */
    async expire() {
      await fetch(`${base(kind)}/__expire`, {
        method: "POST",
        body: JSON.stringify({ credential }),
      });
    },
    /** What the token endpoint was asked and handed out for this workspace. */
    async oauth(): Promise<{
      exchanges: { verifier: string; clientId: string; redirectUri: string }[];
      refreshes: number;
      access: string;
      revoked: string[];
    }> {
      const res = await fetch(`${base(kind)}/__oauth?credential=${credential}`);
      return res.json();
    },
    /**
     * Issue creations (or, with `on`, GitHub's repository or label lists) wait, unanswered, until `hold(false)`: what
     * is sent meanwhile is still on its way.
     */
    async hold(hold: boolean, on?: "repos" | "labels") {
      await fetch(`${base(kind)}/__hold`, {
        method: "POST",
        body: JSON.stringify({ credential, hold, on }),
      });
    },
    /** GitHub: the next `times` reads of the repository (or label) list are refused with `status`. */
    async failList(on: "repos" | "labels", status: number, times = 1) {
      await fetch(`${base(kind)}/__fail`, {
        method: "POST",
        body: JSON.stringify({
          credential,
          status,
          times,
          retryAfter: null,
          on,
        }),
      });
    },
  };
}
