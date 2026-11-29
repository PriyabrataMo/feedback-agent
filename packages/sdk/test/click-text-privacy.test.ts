import { afterEach, expect, test } from "bun:test";
import { type Page, h, openPage } from "./fake-page";

let page: Page | undefined;
afterEach(() => {
  page?.close();
  page = undefined;
});

test("a click's text never holds what is masked, blocked or editable inside the target", () => {
  page = openPage();
  const hidden = ["Jane Doe", "DE89 3704", "1,234.56", "draft reply"];
  const targets = [
    h("button", {}, "Pay ", h("span", { "data-showbug-mask": "" }, hidden[0])),
    h(
      "a",
      { href: "/account" },
      "Account ",
      h("b", { "data-showbug-block": "" }, hidden[1]),
    ),
    h(
      "label",
      {},
      h("span", { "data-private": "" }, `Balance ${hidden[2]}`),
      " details",
    ),
    h(
      "button",
      {},
      "Note ",
      h("div", {}, h("span", { contenteditable: "true" }, hidden[3])),
    ),
    h("button", {}, "Save ", h("span", {}, "changes")), // nothing hidden: kept
  ];
  for (const target of targets) page.click(target);

  const clicks = page.getContext().clicks;
  // Each click is still logged, so the ticket shows what was pressed...
  expect(clicks.map((c) => c.selector)).toEqual([
    "button",
    "a",
    "label",
    "button",
    "button",
  ]);
  // ...but not the words the site hid.
  for (const { text } of clicks)
    for (const words of hidden) expect(text).not.toContain(words);
  expect(clicks[4].text).toBe("Save changes");
});
