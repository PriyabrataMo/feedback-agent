import { describe, expect, test } from "bun:test";
import { isCovered } from "../src/mask-video";

// There is no DOM under `bun test`, so an element is just what isCovered reads from it. The geometry
// (shadow roots, frames, offsets) is the part this cannot reach; it was checked in a real browser.
type Fake = {
  tag: string;
  attrs?: Record<string, string>;
  value?: string;
  marked?: boolean; // matches the block / mask / editor selectors
  inWidget?: boolean;
  doc?: { designMode: string } | "cross-origin" | "throws";
};

const el = ({
  tag,
  attrs = {},
  value = "",
  marked = false,
  inWidget = false,
  doc = "cross-origin",
}: Fake) =>
  ({
    tagName: tag.toUpperCase(),
    value,
    getAttribute: (n: string) => attrs[n] ?? null,
    matches: () => marked,
    closest: () => (inWidget ? {} : null),
    get contentDocument() {
      if (doc === "throws")
        throw new Error("blocked a frame with another origin");
      return doc === "cross-origin" ? null : doc;
    },
  }) as unknown as Element;

describe("isCovered: form controls", () => {
  test("a text field is covered, a checkbox is not", () => {
    expect(isCovered(el({ tag: "input", attrs: { type: "text" } }))).toBe(true);
    expect(isCovered(el({ tag: "input", attrs: { type: "checkbox" } }))).toBe(
      false,
    );
    expect(isCovered(el({ tag: "textarea" }))).toBe(true);
    expect(isCovered(el({ tag: "select" }))).toBe(true);
  });

  test("data-showbug-unmask uncovers a field, except a password", () => {
    const unmask = { "data-showbug-unmask": "" };
    expect(
      isCovered(el({ tag: "input", attrs: { type: "text", ...unmask } })),
    ).toBe(false);
    expect(
      isCovered(el({ tag: "input", attrs: { type: "password", ...unmask } })),
    ).toBe(true);
  });

  test("an unmasked field is still covered while it holds a card number", () => {
    const attrs = { type: "text", "data-showbug-unmask": "" };
    expect(isCovered(el({ tag: "input", attrs, value: "order 1234" }))).toBe(
      false,
    );
    expect(
      isCovered(el({ tag: "input", attrs, value: "4242 4242 4242 4242" })),
    ).toBe(true);
  });
});

describe("isCovered: marked elements and the widget", () => {
  test("an element that matches a block, mask or editor selector is covered", () => {
    expect(isCovered(el({ tag: "div", marked: true }))).toBe(true);
  });

  test("the widget itself is never covered", () => {
    expect(isCovered(el({ tag: "input", inWidget: true }))).toBe(false);
    expect(isCovered(el({ tag: "div", marked: true, inWidget: true }))).toBe(
      false,
    );
  });
});

describe("isCovered: frames", () => {
  test("a frame that cannot be read (cross-origin or sandboxed) is covered whole", () => {
    expect(isCovered(el({ tag: "iframe", doc: "cross-origin" }))).toBe(true);
    expect(isCovered(el({ tag: "iframe", doc: "throws" }))).toBe(true);
    expect(isCovered(el({ tag: "frame", doc: "cross-origin" }))).toBe(true);
  });

  test("data-showbug-unmask on the frame opts out", () => {
    const attrs = { "data-showbug-unmask": "" };
    expect(isCovered(el({ tag: "iframe", attrs, doc: "cross-origin" }))).toBe(
      false,
    );
  });

  test("a frame we can read is walked, not covered, unless it is an editing surface", () => {
    expect(isCovered(el({ tag: "iframe", doc: { designMode: "off" } }))).toBe(
      false,
    );
    expect(isCovered(el({ tag: "iframe", doc: { designMode: "on" } }))).toBe(
      true,
    );
    expect(
      isCovered(
        el({
          tag: "iframe",
          attrs: { "data-showbug-unmask": "" },
          doc: { designMode: "on" },
        }),
      ),
    ).toBe(false);
  });

  test("a frame with a block attribute is covered even when readable", () => {
    expect(
      isCovered(
        el({ tag: "iframe", marked: true, doc: { designMode: "off" } }),
      ),
    ).toBe(true);
  });
});
