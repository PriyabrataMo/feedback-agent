import { expect, test } from "bun:test";
import { UnrecognizedActionError } from "next/dist/client/components/unrecognized-action-error";
import { reloadForNewBuild } from "../src/lib/stale-build";

function env(start = 1_000_000) {
  const stored = new Map<string, string>();
  const seen = { notes: [] as string[], reloads: 0, time: start };
  return {
    seen,
    env: {
      storage: {
        getItem: (k: string) => stored.get(k) ?? null,
        setItem: (k: string, v: string) => void stored.set(k, v),
      },
      now: () => seen.time,
      notify: (m: string) => void seen.notes.push(m),
      reload: () => void (seen.reloads += 1),
    },
  };
}

const stale = () =>
  new UnrecognizedActionError("Server Action abc was not found on the server.");

test("an action the new build does not know says so and reloads", () => {
  const { env: e, seen } = env();
  expect(reloadForNewBuild(stale(), e)).toBe(true);
  expect(seen.notes).toEqual(["Showbug was just updated. Reloading…"]);
  expect(seen.reloads).toBe(1);
});

test("it reloads once: the same refusal right after the reload is left to the caller", () => {
  const { env: e, seen } = env();
  reloadForNewBuild(stale(), e);
  seen.time += 5_000;
  expect(reloadForNewBuild(stale(), e)).toBe(false);
  expect(seen.reloads).toBe(1);
  seen.time += 60_000; // a later deploy, a minute on, reloads again
  expect(reloadForNewBuild(stale(), e)).toBe(true);
  expect(seen.reloads).toBe(2);
});

test("any other error is not touched", () => {
  const { env: e, seen } = env();
  expect(reloadForNewBuild(new Error("network down"), e)).toBe(false);
  expect(reloadForNewBuild({ ok: false }, e)).toBe(false);
  expect(seen.reloads).toBe(0);
  expect(seen.notes).toEqual([]);
});

test("without session storage it never reloads, so it cannot loop", () => {
  const { env: e, seen } = env();
  const broken = {
    ...e,
    storage: {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {},
    },
  };
  expect(reloadForNewBuild(stale(), broken)).toBe(false);
  expect(seen.reloads).toBe(0);
});
