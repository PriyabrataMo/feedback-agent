import { expect, test } from "bun:test";
import { describeBrowser } from "../src/lib/browser";
import { buildCrumbs } from "../src/lib/crumbs";
import { pickOrg } from "../src/lib/last-org";
import { relativeTime } from "../src/lib/relative-time";
import { firstSentence, summarising, titleOf } from "../src/lib/session-text";

const org = { id: "org_1", name: "Acme" };
const projects = [{ id: "prj_1", name: "ux-review" }];

test("settings/tokens reads 'API tokens', not a session id", () => {
  expect(
    buildCrumbs(org, "/settings/tokens", projects).map((c) => c.label),
  ).toEqual(["Acme", "Settings", "API tokens"]);
});

test("settings/integrations reads 'Integrations'", () => {
  expect(
    buildCrumbs(org, "/settings/integrations", projects).map((c) => c.label),
  ).toEqual(["Acme", "Settings", "Integrations"]);
});

test("integrations is a fourth crumb and the project crumb is a link", () => {
  const crumbs = buildCrumbs(org, "/projects/prj_1/integrations", projects);
  expect(crumbs.map((c) => c.label)).toEqual([
    "Acme",
    "Projects",
    "ux-review",
    "Integrations",
  ]);
  expect(crumbs[2]?.href).toBe("/dashboard/org_1/projects/prj_1");
  expect(crumbs[3]?.href).toBeUndefined();
});

test("a project page, a session page and the top levels", () => {
  expect(buildCrumbs(org, "/projects/prj_9", projects).at(-1)?.label).toBe(
    "Project",
  );
  expect(
    buildCrumbs(org, "/sessions/ses_ab12cdef0123", projects).at(-1)?.label,
  ).toBe("Session AB12CD");
  expect(buildCrumbs(org, "", projects).map((c) => c.label)).toEqual([
    "Acme",
    "Projects",
  ]);
  expect(buildCrumbs(org, "/members", projects).at(-1)).toEqual({
    label: "Members",
    href: "/dashboard/org_1/members",
  });
});

test("/dashboard opens the last organisation while you are still in it", () => {
  const orgs = [{ id: "a" }, { id: "b" }];
  expect(pickOrg(orgs, "b")?.id).toBe("b");
  expect(pickOrg(orgs, "gone")?.id).toBe("a");
  expect(pickOrg(orgs, undefined)?.id).toBe("a");
  expect(pickOrg([], "b")).toBeUndefined();
});

test("the browser is named, never shown as a raw user agent", () => {
  const mac =
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36";
  expect(describeBrowser(mac)).toBe("Chrome 158 on macOS");
  expect(describeBrowser(`${mac} Edg/157.0.1`)).toBe("Edge 157 on macOS");
  expect(
    describeBrowser(
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
    ),
  ).toBe("Firefox 140 on Windows");
  expect(
    describeBrowser(
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    ),
  ).toBe("Safari 18 on iOS");
  expect(describeBrowser("curl/8.0")).toBe("Unknown");
  expect(describeBrowser("")).toBe("Unknown");
});

test("a recent time is relative, an old one is a date", () => {
  const now = Date.parse("2026-11-29T12:00:00Z");
  const ago = (ms: number) => new Date(now - ms).toISOString();
  expect(relativeTime(ago(10_000), now)).toBe("just now");
  expect(relativeTime(ago(5 * 60_000), now)).toBe("5 min ago");
  expect(relativeTime(ago(3 * 3_600_000), now)).toBe("3 h ago");
  expect(relativeTime(ago(2 * 86_400_000), now)).toBe("2 d ago");
  expect(relativeTime(ago(30 * 86_400_000), now)).toMatch(/2026/);
  expect(relativeTime(ago(-60_000), now)).toBe("just now"); // a clock a little ahead is not "in the future"
  expect(relativeTime("nope", now)).toBe("");
});

test("a session is named by its title, else the start of its summary", () => {
  expect(
    titleOf({ title: "Save does nothing", summary: "The user clicked." }),
  ).toBe("Save does nothing");
  expect(titleOf({ summary: "The user clicked Save. Nothing happened." })).toBe(
    "The user clicked Save.",
  );
  expect(titleOf({})).toBe("Recorded session");
  expect(firstSentence("x".repeat(200), 20)).toBe(`${"x".repeat(19)}…`);
});

test("'Summarising…' is shown only while a summary is really on its way", () => {
  const now = Date.parse("2026-11-29T12:00:00Z");
  const ended = (minutes: number) =>
    new Date(now - minutes * 60_000).toISOString();
  expect(
    summarising({ summaryStatus: "pending", endedAt: ended(1) }, now),
  ).toBe(true);
  expect(
    summarising({ summaryStatus: "pending", endedAt: ended(60) }, now),
  ).toBe(false); // an old gap
  expect(summarising({ summaryStatus: "ready", endedAt: ended(1) }, now)).toBe(
    false,
  );
  expect(summarising({ summaryStatus: null, endedAt: null }, now)).toBe(false);
});
