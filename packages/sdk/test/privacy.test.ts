import { describe, expect, test } from "bun:test";
import {
  HIDDEN_ATTR,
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
    ])
      expect(fieldPrivacy(attrs(a))).toBe("masked");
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
    expect(maskInput("4242 4242 4242 4242", el({ autocomplete: "cc-number" }))).toBe(
      "********",
    );
  });
  test("default fields are starred", () => {
    expect(maskInput("hello", el({}))).toBe("*****");
  });
  test("unmasked fields still lose card numbers", () => {
    expect(
      maskInput("pay 4242424242424242", el({ "data-showbug-unmask": "" })),
    ).toBe("pay [REDACTED]");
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
