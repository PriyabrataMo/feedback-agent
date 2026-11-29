import { expect, type Locator } from "@playwright/test";

/**
 * The pages are rendered on the server, so a control is visible before React has attached to it, and a click,
 * a typed value or a choice made in that window is lost (React then resets controlled fields too). Playwright
 * waits for visibility, not for that, so every first touch of such a control goes through here.
 */
export const hydrated = (target: Locator) =>
  expect
    .poll(
      () =>
        target.evaluate((el) =>
          Object.keys(el).some((key) => key.startsWith("__reactProps$")),
        ),
      {
        message: "React has not hydrated the control",
      },
    )
    .toBe(true);

export const act = {
  async click(target: Locator) {
    await hydrated(target);
    await target.click();
  },
  async fill(target: Locator, value: string) {
    await hydrated(target);
    await target.fill(value);
  },
  async select(target: Locator, option: string | { label: string }) {
    await hydrated(target);
    await target.selectOption(option);
  },
  /**
   * A searchable picker (components/integrations/target-picker.tsx): opens it and chooses each option by name. A
   * single choice closes it; a multiple one stays open, so it is closed with Escape.
   */
  async pick(target: Locator, ...names: string[]) {
    await hydrated(target);
    await target.click();
    const list = target.page().getByRole("listbox");
    // Read before choosing: a single choice closes the list, and Escape then would close what it sits in.
    const multiple = (await list.getAttribute("aria-multiselectable")) === "true";
    for (const name of names)
      await list.getByRole("option", { name, exact: true }).click();
    if (multiple) await target.page().keyboard.press("Escape");
    await expect(list).toBeHidden();
  },
};
