import { rand } from "./api";
import { GITHUB_PORT, LINEAR_PORT } from "./env";

export type FakeIssue = {
  id: string;
  key: string;
  title: string;
  body: string;
  labels: string[];
  target: string;
};

const base = (kind: "linear" | "github") =>
  `http://127.0.0.1:${kind === "linear" ? LINEAR_PORT : GITHUB_PORT}`;

/**
 * Credentials only this test uses, and what the fake provider (scripts/providers.ts) did with them. The name
 * is the workspace or the user the connection will say it is connected as.
 */
export function provider(kind: "linear" | "github") {
  const name = `${kind === "linear" ? "acme" : "octo"}-${rand()}`;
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
    /** The next `times` issue creations are refused with `status`, and it says to try again in a second. */
    async fail(status: number, times = 1) {
      await fetch(`${base(kind)}/__fail`, {
        method: "POST",
        body: JSON.stringify({ credential, status, times }),
      });
    },
    /** Issue creations wait, unanswered, until `hold(false)`: what is sent meanwhile is still on its way. */
    async hold(hold: boolean) {
      await fetch(`${base(kind)}/__hold`, {
        method: "POST",
        body: JSON.stringify({ credential, hold }),
      });
    },
  };
}
