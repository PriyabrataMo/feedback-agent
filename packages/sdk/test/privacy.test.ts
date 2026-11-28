import { describe, expect, test } from "bun:test";
import {
  EDITABLE_SELECTOR,
  HIDDEN_ATTR,
  MASK_INPUT_OPTIONS,
  MASK_TEXT_SELECTOR,
  coveredInVideo,
  fieldPrivacy,
  luhn,
  maskInput,
  redactCardNumbers,
  scrubEvent,
} from "../src/privacy";

const attrs = (a: Record<string, string>) => (n: string) => a[n];

describe("luhn", () => {
  test("valid and invalid numbers", () => {
    expect(luhn("4242424242424242")).toBe(true);
    expect(luhn("378282246310005")).toBe(true); // Amex
    expect(luhn("5555555555554444")).toBe(true);
    expect(luhn("4242424242424241")).toBe(false);
  });
});

describe("redactCardNumbers", () => {
  test("plain, spaced and dashed card numbers", () => {
    expect(redactCardNumbers("4242424242424242")).toBe("[REDACTED]");
    expect(redactCardNumbers("card 4242 4242 4242 4242 ok")).toBe(
      "card [REDACTED] ok",
    );
    expect(redactCardNumbers("5555-5555-5555-4444")).toBe("[REDACTED]");
    expect(redactCardNumbers("amex 3782 822463 10005")).toBe("amex [REDACTED]");
  });
  test("a card number followed by a CVC or expiry is still caught", () => {
    expect(redactCardNumbers("4242 4242 4242 4242 123")).toBe("[REDACTED]");
    // The whole digit run goes, so the expiry month goes with it.
    expect(redactCardNumbers("4242424242424242 12/34")).toBe("[REDACTED]/34");
  });
  test("leaves non-cards alone", () => {
    expect(redactCardNumbers("4242 4242 4242 4241")).toBe(
      "4242 4242 4242 4241",
    );
    expect(redactCardNumbers("at 1732800000000 ms")).toBe(
      "at 1732800000000 ms",
    ); // timestamp, starts with 1
    expect(redactCardNumbers("order 12345")).toBe("order 12345");
    expect(redactCardNumbers("id 42424242424242424242424")).toBe(
      "id 42424242424242424242424",
    ); // longer than any card
  });
});

describe("fieldPrivacy", () => {
  test("card, password and one-time-code fields are secret", () => {
    for (const a of [
      { autocomplete: "cc-number" },
      { autocomplete: "billing cc-csc" },
      { autocomplete: "cc-exp" },
      { autocomplete: "cc-exp-month" },
      { autocomplete: "current-password" },
      { autocomplete: "new-password" },
      { autocomplete: "one-time-code" },
      { type: "password" },
      { type: "PASSWORD" },
      { name: "cardNumber" },
      { name: "card_number" },
      { id: "cvv" },
      { name: "cvc2" },
      { name: "iban" },
      { id: "user-ssn" },
      { name: "panNumber" },
      { name: "pan" },
    ])
      expect(fieldPrivacy(attrs(a))).toBe("secret");
  });
  test("other fields are masked by default", () => {
    for (const a of [
      {},
      { type: "text" },
      { name: "company" },
      { name: "businessName" },
      { id: "panel-search" },
      { name: "email" },
      { type: "tel", name: "pin" },
      { name: "otp" },
    ])
      expect(fieldPrivacy(attrs(a))).toBe("masked");
  });
  test("hidden inputs are secret, and data-showbug-unmask does not lift that", () => {
    expect(fieldPrivacy(attrs({ type: "hidden" }))).toBe("secret");
    expect(fieldPrivacy(attrs({ type: "HIDDEN" }))).toBe("secret");
    expect(
      fieldPrivacy(attrs({ type: "hidden", "data-showbug-unmask": "" })),
    ).toBe("secret");
  });
  test("data-showbug-unmask shows a field, but never a card or password field", () => {
    expect(fieldPrivacy(attrs({ "data-showbug-unmask": "" }))).toBe("shown");
    expect(
      fieldPrivacy(attrs({ "data-showbug-unmask": "", name: "card-reader" })),
    ).toBe("shown");
    expect(
      fieldPrivacy(attrs({ "data-showbug-unmask": "", type: "password" })),
    ).toBe("secret");
    expect(
      fieldPrivacy(
        attrs({ "data-showbug-unmask": "", autocomplete: "cc-number" }),
      ),
    ).toBe("secret");
  });
});

describe("maskInput", () => {
  const el = (a: Record<string, string>) =>
    ({ getAttribute: (n: string) => a[n] ?? null }) as unknown as HTMLElement;
  test("secret fields hide the length too", () => {
    expect(
      maskInput("4242 4242 4242 4242", el({ autocomplete: "cc-number" })),
    ).toBe("********");
  });
  test("default fields are starred", () => {
    expect(maskInput("hello", el({}))).toBe("*****");
  });
  test("unmasked fields still lose card numbers", () => {
    expect(
      maskInput("pay 4242424242424242", el({ "data-showbug-unmask": "" })),
    ).toBe("pay [REDACTED]");
  });
  test("a hidden input's token is replaced whole, length included", () => {
    expect(maskInput("tok_8f2a9c", el({ type: "hidden" }))).toBe("********");
    expect(
      maskInput(
        "tok_8f2a9c",
        el({ type: "hidden", "data-showbug-unmask": "" }),
      ),
    ).toBe("********");
  });
});

describe("MASK_INPUT_OPTIONS", () => {
  test("keeps rrweb's maskAllInputs types and adds hidden and file", () => {
    // rrweb 2.2.2 expands maskAllInputs to exactly these; passing options replaces that list.
    for (const type of [
      "color",
      "date",
      "datetime-local",
      "email",
      "month",
      "number",
      "range",
      "search",
      "tel",
      "text",
      "time",
      "url",
      "week",
      "textarea",
      "select",
      "password",
      "hidden",
      "file",
    ])
      expect(MASK_INPUT_OPTIONS[type as keyof typeof MASK_INPUT_OPTIONS]).toBe(
        true,
      );
  });
  test("checkbox and radio stay recordable: their value is a label and their state is the point", () => {
    expect("checkbox" in MASK_INPUT_OPTIONS).toBe(false);
    expect("radio" in MASK_INPUT_OPTIONS).toBe(false);
  });
});

describe("masked text selector", () => {
  test("keeps data-showbug-mask and adds editors, except where data-showbug-unmask is set", () => {
    expect(MASK_TEXT_SELECTOR).toContain("[data-showbug-mask]");
    expect(MASK_TEXT_SELECTOR).toContain(EDITABLE_SELECTOR);
    for (const value of ['""', '"true" i', '"plaintext-only" i'])
      expect(EDITABLE_SELECTOR).toContain(`[contenteditable=${value}]`);
    expect(EDITABLE_SELECTOR).not.toContain('"false"');
    expect(EDITABLE_SELECTOR).toContain(":not([data-showbug-unmask])");
  });
});

describe("coveredInVideo", () => {
  test("every control that can hold typed text is covered, with no name to guess", () => {
    for (const [tag, a] of [
      ["input", {}],
      ["input", { type: "text" }],
      ["input", { type: "text", name: "otp" }], // one-time code
      ["input", { type: "tel", name: "pin" }],
      ["input", { type: "text", name: "apiKey" }],
      ["input", { type: "text", value: "hunter2" }], // a password field after its "show" toggle
      ["input", { type: "email" }],
      ["input", { type: "number" }],
      ["input", { type: "search" }],
      ["input", { type: "date" }],
      ["input", { type: "file" }], // shows the file name
      ["input", { type: "TEXT" }],
      ["input", { type: "not-a-real-type" }], // browsers treat it as text
      ["textarea", {}],
      ["select", {}],
    ] as [string, Record<string, string>][])
      expect([tag, a, coveredInVideo(tag, attrs(a))]).toEqual([tag, a, true]);
  });
  test("password, card, one-time-code and hidden fields are covered whatever the opt-out says", () => {
    for (const a of [
      { type: "password" },
      { type: "password", "data-showbug-unmask": "" },
      { autocomplete: "cc-number", "data-showbug-unmask": "" },
      { autocomplete: "one-time-code" },
      { type: "hidden" },
      { name: "cardNumber" },
    ])
      expect(coveredInVideo("input", attrs(a))).toBe(true);
  });
  test("plain controls are not covered: nothing typed is in them", () => {
    for (const type of [
      "checkbox",
      "radio",
      "button",
      "submit",
      "reset",
      "image",
      "range",
      "color",
      "CHECKBOX",
    ])
      expect([type, coveredInVideo("input", attrs({ type }))]).toEqual([
        type,
        false,
      ]);
  });
  test("a plain control with a secret-looking name is still covered", () => {
    expect(
      coveredInVideo("input", attrs({ type: "checkbox", name: "cardOnFile" })),
    ).toBe(true);
  });
  test("data-showbug-unmask uncovers an ordinary field", () => {
    expect(
      coveredInVideo(
        "input",
        attrs({ type: "text", "data-showbug-unmask": "" }),
      ),
    ).toBe(false);
    expect(
      coveredInVideo("textarea", attrs({ "data-showbug-unmask": "" })),
    ).toBe(false);
  });
});

describe("scrubEvent", () => {
  test("full snapshot: text redacted, fields and blocked nodes tagged, widget left alone", () => {
    const event = {
      type: 2,
      data: {
        node: {
          type: 0,
          childNodes: [
            { type: 3, textContent: "Paid with 4242 4242 4242 4242" },
            {
              type: 2,
              tagName: "input",
              attributes: { name: "q", placeholder: "4242424242424242" },
              childNodes: [],
            },
            {
              type: 2,
              tagName: "input",
              attributes: { name: "q", "data-showbug-unmask": "" },
              childNodes: [],
            },
            {
              type: 2,
              tagName: "div",
              attributes: { rr_width: "10px", rr_height: "10px" },
              childNodes: [],
            },
            {
              type: 2,
              tagName: "div",
              attributes: { class: "showbug-widget", rr_width: "1px" },
              childNodes: [],
            },
          ],
        },
      },
    };
    const [text, field, shown, blocked, widget] = scrubEvent(event).data.node
      .childNodes as any[];
    expect(text.textContent).toBe("Paid with [REDACTED]");
    expect(field.attributes.placeholder).toBe("[REDACTED]");
    expect(HIDDEN_ATTR in field.attributes).toBe(true);
    expect(HIDDEN_ATTR in shown.attributes).toBe(false);
    expect(HIDDEN_ATTR in blocked.attributes).toBe(true);
    expect(HIDDEN_ATTR in widget.attributes).toBe(false);
  });
  test("mutations and input events", () => {
    const m = scrubEvent({
      type: 3,
      data: {
        source: 0,
        adds: [{ node: { type: 3, textContent: "4242424242424242" } }],
        texts: [{ id: 1, value: "card 4242-4242-4242-4242" }],
        attributes: [{ id: 2, attributes: { value: "4242424242424242" } }],
      },
    });
    expect(m.data.adds[0].node.textContent).toBe("[REDACTED]");
    expect(m.data.texts[0].value).toBe("card [REDACTED]");
    expect(m.data.attributes[0].attributes.value).toBe("[REDACTED]");
    const i = scrubEvent({
      type: 3,
      data: { source: 5, text: "4242424242424242" },
    });
    expect(i.data.text).toBe("[REDACTED]");
  });
});

describe("scrubEvent: anti-forgery tokens in <meta>", () => {
  const meta = (id: number, name: string, content = "tok_9f8e7d") => ({
    id,
    type: 2,
    tagName: "meta",
    attributes: { name, content },
    childNodes: [],
  });
  const snapshot = (...children: unknown[]) => ({
    type: 2,
    data: { node: { id: 1, type: 0, childNodes: children } },
  });

  test("the content of csrf, xsrf and token metas is dropped from a snapshot", () => {
    const nodes = scrubEvent(
      snapshot(
        meta(2, "csrf-token"),
        meta(3, "xsrf-token"),
        meta(4, "authenticity_token"),
        meta(5, "CSRF-Param"),
        meta(6, "viewport", "width=device-width"),
        meta(7, "description", "A page"),
      ),
    ).data.node.childNodes as any[];
    expect(nodes.slice(0, 4).map((n) => n.attributes.content)).toEqual([
      "",
      "",
      "",
      "",
    ]);
    expect(nodes[4].attributes.content).toBe("width=device-width");
    expect(nodes[5].attributes.content).toBe("A page");
  });

  test("a meta added later is scrubbed, and so is a later change to its content", () => {
    scrubEvent(snapshot());
    const added = scrubEvent({
      type: 3,
      data: { source: 0, adds: [{ node: meta(20, "csrf-token") }] },
    });
    expect(added.data.adds[0].node.attributes.content).toBe("");
    const changed = scrubEvent({
      type: 3,
      data: {
        source: 0,
        attributes: [
          { id: 20, attributes: { content: "tok_rotated" } },
          { id: 21, attributes: { content: "kept" } }, // some other element
        ],
      },
    });
    expect(changed.data.attributes[0].attributes.content).toBe("");
    expect(changed.data.attributes[1].attributes.content).toBe("kept");
  });

  test("a full snapshot starts over: its ids mean different nodes", () => {
    scrubEvent(snapshot(meta(30, "csrf-token")));
    scrubEvent(snapshot()); // a new snapshot, in which id 30 is something else
    const changed = scrubEvent({
      type: 3,
      data: {
        source: 0,
        attributes: [{ id: 30, attributes: { content: "x" } }],
      },
    });
    expect(changed.data.attributes[0].attributes.content).toBe("x");
  });
});

describe("scrubEvent: maskAllText", () => {
  const withAttrs = () => ({
    type: 2,
    data: {
      node: {
        type: 0,
        childNodes: [
          {
            type: 2,
            tagName: "img",
            attributes: {
              alt: "Jane Doe",
              title: "jane@example.com",
              src: "/a.png",
            },
            childNodes: [],
          },
          {
            type: 2,
            tagName: "li",
            attributes: { value: "3", "aria-label": "item 3" },
            childNodes: [],
          },
        ],
      },
    },
  });

  test("off by default: attribute text stays, apart from card numbers", () => {
    const [img] = scrubEvent(withAttrs()).data.node.childNodes as any[];
    expect(img.attributes.alt).toBe("Jane Doe");
    expect(img.attributes.title).toBe("jane@example.com");
  });

  test("on: attribute text is starred, but not src and not a numeric value", () => {
    const [img, li] = scrubEvent(withAttrs(), { maskAllText: true }).data.node
      .childNodes as any[];
    expect(img.attributes.alt).toBe("**** ***");
    expect(img.attributes.title).toBe("*".repeat("jane@example.com".length));
    expect(img.attributes.src).toBe("/a.png");
    expect(li.attributes.value).toBe("3");
    expect(li.attributes["aria-label"]).toBe("**** *");
  });

  test("on: a mutation that sets a title is starred too", () => {
    const m = scrubEvent(
      {
        type: 3,
        data: {
          source: 0,
          attributes: [{ id: 5, attributes: { title: "Jane" } }],
        },
      },
      { maskAllText: true },
    );
    expect(m.data.attributes[0].attributes.title).toBe("****");
  });
});
