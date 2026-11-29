import { afterEach, expect, test } from "bun:test";
import { type FakeElement, type Page, h, openPage } from "./fake-page";

let page: Page | undefined;
afterEach(() => {
  page?.close();
  page = undefined;
});

/** In a browser a form's inputs shadow its own properties: with <input name="id">, form.id is that input. */
const formWith = (name: string, ...children: FakeElement[]) => {
  const input = h("input", { type: "hidden", name });
  const form = h("form", {}, input, ...children);
  Object.defineProperty(form, name, { value: input });
  return form;
};

test("an input named id does not rename its form in a click's selector", () => {
  page = openPage();
  const save = h("button", {}, "Save");
  h("main", {}, formWith("id", save));
  page.click(save);
  expect(page.getContext().clicks.map((c) => c.selector)).toEqual([
    "main > form > button",
  ]);
});

test("a click that cannot be described is left out, and never throws into the page", () => {
  page = openPage();
  const save = h("button", {}, "Save");
  h("main", {}, formWith("tagName", save));
  page.click(save); // the page's own error handlers would see a TypeError from the SDK
  page.click(h("button", {}, "Next"));
  expect(page.getContext().clicks.map((c) => c.text)).toEqual(["Next"]);
});

test("an unhandled rejection whose reason cannot be inspected is still noted, and never throws into the page", () => {
  page = openPage();
  const { proxy, revoke } = Proxy.revocable({}, {});
  revoke();
  const event = new Event("unhandledrejection");
  Object.defineProperty(event, "reason", { value: proxy });
  dispatchEvent(event);
  console.error("still recording");
  expect(
    page
      .getContext()
      .consoleErrors.map(({ level, message }) => [level, message]),
  ).toEqual([
    ["unhandledrejection", "[Unserializable]"],
    ["error", "still recording"],
  ]);
});
