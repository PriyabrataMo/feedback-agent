import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** WCAG 2.2 AA, as .audit/a11y-report.md checked it. */
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

/** Fails on any serious or critical axe violation on the page as it is now, naming each rule and where. */
export async function expectAccessible(page: Page, label: string) {
  // Colours read mid fade-in or mid hover transition are not the ones a reader sees: let them settle.
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every(
        (a) =>
          a.playState !== "running" ||
          a.effect?.getTiming().iterations === Infinity,
      ),
  );
  const { violations } = await new AxeBuilder({ page })
    .withTags(TAGS)
    .analyze();
  const bad = violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map(
      (v) =>
        `${v.id} (${v.impact}): ${v.help}: ${v.nodes
          .slice(0, 5)
          .map((node) => `${node.target.join(" ")} ${node.html.slice(0, 160)}`)
          .join(", ")}`,
    );
  expect(bad, `axe on ${label}`).toEqual([]);
}
