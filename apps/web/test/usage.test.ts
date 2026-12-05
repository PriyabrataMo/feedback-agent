import { expect, test } from "bun:test";
import {
  READABLE,
  READABLE_PARAMS,
  queriesForHref,
} from "../src/lib/query/queries";
import {
  bannerText,
  formatBytes,
  formatMinutes,
  isPeriod,
  levelOf,
  meter,
  percentOf,
  periodLabel,
  periodRange,
  recentPeriods,
  usageCsv,
  type Usage,
} from "../src/lib/usage";

const usage = (
  used: number,
  included: number | null,
  current = true,
): Usage => ({
  period: "2026-12",
  current,
  periodStart: "2026-12-01T00:00:00Z",
  periodEnd: "2027-01-01T00:00:00Z",
  plan: {
    id: "team",
    name: "Team",
    reportsPerPeriod: included,
    maxReportSeconds: 300,
    projects: 3,
    seats: null,
    retentionDaysChoices: [10, 15, 30, 45, 60, 90],
    orgDailySessions: 100,
    features: ["integrations", "cli"],
    overridden: [],
  },
  meters: {
    reports: { used, included },
    sessions: used + 4,
    voiceCalls: used,
    voiceSeconds: 5400,
    storageBytes: 3 * 1024 ** 2,
    deliveries: 2,
    aiSummaries: used,
    projects: { used: 2, allowed: 3 },
    seats: { used: 4, allowed: null },
    retention: { days: 90, max: 90 },
  },
  percent: percentOf(used, included),
  level: levelOf(percentOf(used, included)),
  byProject: [
    {
      projectId: "prj_1",
      name: '=HYPERLINK("x"), Checkout',
      reports: used,
      sessions: used + 4,
      voiceSeconds: 5400,
      storageBytes: 3 * 1024 ** 2,
      deliveries: 2,
    },
    {
      projectId: "prj_gone",
      name: null,
      reports: 0,
      sessions: 0,
      voiceSeconds: 0,
      storageBytes: 0,
      deliveries: 0,
    },
  ],
  trend: [],
});

test("a bar is amber from 80% and red from 100%, and is never drawn past full", () => {
  expect(levelOf(79)).toBe("ok");
  expect(levelOf(80)).toBe("warning");
  expect(levelOf(99)).toBe("warning");
  expect(levelOf(100)).toBe("reached");
  expect(levelOf(null)).toBe("ok");
  expect(meter("Reports", 120, 150)).toMatchObject({
    percent: 80,
    level: "warning",
    fill: 80,
  });
  expect(meter("Reports", 300, 150)).toMatchObject({
    percent: 200,
    level: "reached",
    fill: 100,
  });
  expect(meter("Seats", 40, null)).toMatchObject({
    percent: null,
    level: "ok",
    fill: 0,
  });
});

test("a meter says what it shows to a screen reader", () => {
  expect(meter("Reports", 128, 150).label).toBe(
    "Reports: 128 of 150 used (85%), nearing the plan figure",
  );
  expect(meter("Reports", 150, 150).label).toBe(
    "Reports: 150 of 150 used (100%), plan figure reached",
  );
  expect(meter("Seats", 4, null).label).toBe("Seats: 4 used, no limit");
});

test("the banner shows from 80% of the included reports, this month only", () => {
  expect(bannerText(usage(119, 150))).toBeNull();
  expect(bannerText(usage(128, 150))).toBe(
    "You've used 85% of the reports in your plan this month.",
  );
  expect(bannerText(usage(160, 150))).toContain("You've used all 150 reports");
  expect(bannerText(usage(160, 150))).toContain("Reports keep working");
  expect(bannerText(usage(160, 150, false))).toBeNull();
  expect(bannerText(usage(9000, null))).toBeNull();
});

test("periods, minutes and bytes read the way the page shows them", () => {
  expect(isPeriod("2026-12")).toBe(true);
  for (const bad of ["2026-13", "2026-1", "26-12", "", null, undefined])
    expect(isPeriod(bad)).toBe(false);
  expect(periodLabel("2026-12")).toBe("December 2026");
  expect(periodLabel("2027-01", "short")).toBe("Jan");
  expect(periodRange("2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z")).toBe(
    "1 Dec – 31 Dec 2026",
  );
  expect(recentPeriods("2027-02", 4)).toEqual([
    "2027-02",
    "2027-01",
    "2026-12",
    "2026-11",
  ]);
  expect(formatMinutes(5400)).toBe("90 min");
  expect(formatBytes(0)).toBe("0 B");
  expect(formatBytes(1536)).toBe("1.5 KB");
  expect(formatBytes(3 * 1024 ** 3)).toBe("3.0 GB");
});

test("the CSV has a row per project and a total, and no cell a spreadsheet would run", () => {
  const lines = usageCsv(usage(120, 150)).trimEnd().split("\n");
  expect(lines[0]).toBe(
    "period,project_id,project,reports,sessions,voice_minutes,storage_mb,deliveries",
  );
  expect(lines[1]).toBe(
    `2026-12,prj_1,"'=HYPERLINK(""x""), Checkout",120,124,90,3,2`,
  );
  expect(lines[2]).toBe("2026-12,prj_gone,Deleted project,0,0,0,0,0");
  expect(lines[3]).toBe("2026-12,,Total,120,124,90,3,2");
});

test("the browser may read usage, with a month and nothing else", () => {
  expect(READABLE.some((r) => r.test("/orgs/org_1/usage"))).toBe(true);
  expect(READABLE.some((r) => r.test("/orgs/org_1/usage/events"))).toBe(false);
  expect(READABLE_PARAMS.period?.test("2026-12")).toBe(true);
  expect(READABLE_PARAMS.period?.test("2026-12&x=1")).toBe(false);
  const warmed = queriesForHref("/dashboard/org_1/settings/usage").map(
    (q) => q.path,
  );
  expect(warmed).toContain("/orgs/org_1/usage");
  expect(queriesForHref("/dashboard/org_1/settings/usage")[1]?.minRole).toBe(
    "admin",
  );
});
