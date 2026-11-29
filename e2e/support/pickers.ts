import { expect, type Locator, type Page } from "@playwright/test";

/** The chosen labels, as the removable chips under a label picker show them, in order. Retried like any expect. */
export async function expectChips(scope: Locator, names: string[]) {
  const chips = scope
    .getByRole("list", { name: "Chosen labels" })
    .getByRole("listitem");
  if (names.length === 0) await expect(chips).toHaveCount(0);
  else await expect(chips).toHaveText(names);
}

/**
 * Records, from the first paint, every distinct thing a destination card's pickers show: the text of each picker
 * button and the chips. Call before the page loads; `seen()` returns what was shown, in order. A picker that
 * flickers (to "Loading…", to empty, back again) leaves more than one entry.
 */
export async function watchCard(page: Page, kind: string) {
  await page.addInitScript((kind) => {
    const seen: string[] = [];
    (window as unknown as { __seen: string[] }).__seen = seen;
    const look = () => {
      const card = document.querySelector(`[data-destination="${kind}"]`);
      if (!card) return;
      const buttons = Array.from(
        card.querySelectorAll('[role="combobox"]'),
      ).map((b) => b.textContent);
      const chips = Array.from(
        card.querySelectorAll('[aria-label="Chosen labels"] li'),
      ).map((li) => li.textContent);
      const now = `${buttons.join(" | ")} || ${chips.join(", ")}`;
      if (seen.at(-1) !== now) seen.push(now);
    };
    new MutationObserver(look).observe(document, {
      subtree: true,
      childList: true,
      characterData: true,
    });
  }, kind);
  return {
    seen: () =>
      page.evaluate(() => (window as unknown as { __seen: string[] }).__seen),
  };
}
