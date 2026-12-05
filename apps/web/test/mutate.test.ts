import { expect, test } from "bun:test";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { type Outcome, changeWith, patch } from "../src/lib/query/mutate";

type Triage = { state: string; priority: string };
const SESSION = ["org", "o1", "session", "s1"];
const LIST = ["org", "o1", "sessions"];
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The API, and server actions as Next sends them: one at a time, each applied a moment after it starts. */
function server(start: Triage) {
  let row = { ...start };
  let queue: Promise<unknown> = Promise.resolve();
  return {
    row: () => row,
    read: async (): Promise<Triage> => {
      const seen = { ...row };
      await sleep(5);
      return seen;
    },
    action:
      (edit: Partial<Triage>, refuse = false) =>
      (): Promise<Outcome<Triage>> => {
        const run = queue.then(async (): Promise<Outcome<Triage>> => {
          await sleep(20);
          if (refuse) return { ok: false, error: "No." };
          row = { ...row, ...edit };
          return { ok: true, data: { ...row } };
        });
        queue = run;
        return run;
      },
  };
}

/** A session page: its cache, what it showed, and triage changes made the way changes.ts makes them. */
async function page(api: ReturnType<typeof server>) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  const shown: string[] = [];
  const observer = new QueryObserver<Triage>(client, {
    queryKey: SESSION,
    queryFn: api.read,
  });
  const stop = observer.subscribe(({ data }) => {
    const now = data && `${data.state}/${data.priority}`;
    if (now && shown.at(-1) !== now) shown.push(now);
  });
  await sleep(20);
  const set = (edit: Partial<Triage>, refuse = false) =>
    changeWith(client, {
      name: "updateSession",
      work: api.action(edit, refuse),
      invalidate: [SESSION, LIST],
      optimistic: (c) =>
        patch<Triage>(c, SESSION, (row) => ({ ...row, ...edit })),
    });
  return { client, shown, set, stop };
}

test("a second change made before the first is back is not undone by the first one's refetch", async () => {
  const api = server({ state: "new", priority: "low" });
  const { shown, set, stop } = await page(api);
  // "2" then "p" → High, quicker than the first server action: the second waits behind it.
  await Promise.all([set({ state: "triaged" }), set({ priority: "high" })]);
  await sleep(60);
  stop();
  expect(api.row()).toEqual({ state: "triaged", priority: "high" });
  // Each guess shows at once, and nothing goes back to an older value on the way.
  expect(shown).toEqual(["new/low", "triaged/low", "triaged/high"]);
});

test("a lone change still refetches as soon as it is back", async () => {
  const api = server({ state: "new", priority: "low" });
  const { client, shown, stop } = await page(api);
  // Not optimistic: the caller waits for the refetch, so the screen shows the server's answer when it returns.
  const done = await changeWith(client, {
    name: "updateSession",
    work: api.action({ state: "done" }),
    invalidate: [SESSION],
  });
  stop();
  expect(done.ok).toBe(true);
  expect(shown).toEqual(["new/low", "done/low"]);
});

test("a refused change behind another is put back, and the screen ends at what the server has", async () => {
  const api = server({ state: "new", priority: "low" });
  const { shown, set, stop } = await page(api);
  const [first, second] = await Promise.all([
    set({ state: "triaged" }),
    set({ priority: "high" }, true),
  ]);
  await sleep(60);
  stop();
  expect([first.ok, second.ok]).toEqual([true, false]);
  expect(api.row()).toEqual({ state: "triaged", priority: "low" });
  expect(shown.at(-1)).toBe("triaged/low");
});

test("a change that never reaches the server answers a refusal and puts the guess back, rather than throwing", async () => {
  const api = server({ state: "new", priority: "low" });
  const { client, shown, stop } = await page(api);
  const done = await changeWith(client, {
    name: "updateSession",
    // What a server action does offline, or when the function times out: it throws, it does not answer.
    work: () => Promise.reject(new TypeError("Failed to fetch")),
    invalidate: [SESSION],
    optimistic: (c) =>
      patch<Triage>(c, SESSION, (row) => ({ ...row, state: "done" })),
  });
  await sleep(30);
  stop();
  expect(done.ok).toBe(false);
  expect(done.ok ? "" : done.error).toContain("could not be reached");
  expect(shown.at(-1)).toBe("new/low");
});
