/**
 * Privacy rules shared by the DOM replay, the video and the diagnostics.
 * Site owners mark elements with data-showbug-mask (text hidden), data-showbug-block (replaced by a box)
 * and data-showbug-unmask (a form field shown as typed). data-private is the older name for block.
 */

export const BLOCK_SELECTOR = "[data-showbug-block],[data-private]";
export const MASK_TEXT_SELECTOR = "[data-showbug-mask]";
/** Added to recorded nodes the replay must draw as "Hidden for privacy". */
export const HIDDEN_ATTR = "data-showbug-hidden";
/** Class on the widget's own host element, which stays visible in the video. */
export const WIDGET_CLASS = "showbug-widget";

const REDACTED = "[REDACTED]";

export function luhn(digits: string): boolean {
  let sum = 0;
  for (let i = 0; i < digits.length; i++) {
    let d = digits.charCodeAt(digits.length - 1 - i) - 48;
    if (i % 2) d = d * 2 > 9 ? d * 2 - 9 : d * 2;
    sum += d;
  }
  return sum % 10 === 0;
}

// Card numbers start with 2-6 (Visa, Mastercard, Amex, Discover...), so millisecond timestamps never match.
const CARD_RUN = /(?<!\d)[2-6](?:[ -]?\d){12,18}(?!\d)/g;

/** True if a run is a card number, also when more digits (a CVC, an expiry) follow it after a separator. */
const isCard = (run: string): boolean => {
  const digits = run.replace(/[ -]/g, "");
  if (luhn(digits)) return true;
  let len = 0;
  for (const group of run.split(/[ -]/)) {
    len += group.length;
    if (len >= 13 && len < digits.length && luhn(digits.slice(0, len)))
      return true;
  }
  return false;
};

/** Replaces Luhn-valid 13-19 digit runs (spaces or dashes allowed) with [REDACTED]. */
export const redactCardNumbers = (text: string): string =>
  text.replace(CARD_RUN, (run) => (isCard(run) ? REDACTED : run));

export const hasCardNumber = (text: string): boolean =>
  redactCardNumbers(text) !== text;

const ALWAYS_SECRET_AUTOCOMPLETE =
  /\b(cc-number|cc-csc|cc-exp(-month|-year)?|current-password|new-password|one-time-code)\b/i;
const SECRET_TOKEN = /^(card\w*|cvv2?|cvc2?|csc|iban|ssn|pan)$/;

const words = (value: string) =>
  value
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .toLowerCase()
    .split(/[^a-z0-9]+/);

export type FieldPrivacy = "secret" | "masked" | "shown";

/**
 * How a form field is recorded. `attr` reads an attribute (from a live element or a serialized rrweb node).
 * - secret: card, password and one-time-code fields, and names/ids like card, cvv, iban, ssn, pan.
 *   Hidden in the replay and covered in the video. data-showbug-unmask lifts only the name/id guess.
 * - masked: every other field, hidden in the replay (privacy by default) but visible in the video.
 * - shown: data-showbug-unmask.
 */
export function fieldPrivacy(
  attr: (name: string) => string | null | undefined,
): FieldPrivacy {
  if (
    attr("type")?.toLowerCase() === "password" ||
    ALWAYS_SECRET_AUTOCOMPLETE.test(attr("autocomplete") ?? "")
  )
    return "secret";
  if (attr("data-showbug-unmask") != null) return "shown";
  const named = `${attr("name") ?? ""} ${attr("id") ?? ""}`;
  return words(named).some((w) => SECRET_TOKEN.test(w)) ? "secret" : "masked";
}

const FORM_TAGS = new Set(["input", "textarea", "select"]);
/** Attributes that carry visible text; src/href/style are left alone so data URLs and styles stay intact. */
const TEXT_ATTRS = [
  "value",
  "placeholder",
  "title",
  "alt",
  "aria-label",
  "aria-valuetext",
];

/** rrweb maskInputFn: secrets lose even their length; unmasked fields still lose card numbers. */
export function maskInput(text: string, el: HTMLElement | null): string {
  const privacy = el ? fieldPrivacy((n) => el.getAttribute(n)) : "masked";
  if (privacy === "secret") return "********";
  if (privacy === "masked") return "*".repeat(text.length);
  return redactCardNumbers(text);
}

type SerializedNode = {
  type: number;
  tagName?: string;
  textContent?: string;
  attributes?: Record<string, unknown>;
  childNodes?: SerializedNode[];
};

function scrubNode(node: SerializedNode) {
  if (typeof node.textContent === "string")
    node.textContent = redactCardNumbers(node.textContent);
  const attrs = node.attributes;
  if (attrs) {
    scrubAttributes(attrs);
    const isWidget = String(attrs.class ?? "").includes(WIDGET_CLASS);
    const isField =
      FORM_TAGS.has(node.tagName ?? "") &&
      fieldPrivacy((n) => attrs[n] as string | undefined) !== "shown";
    // rrweb keeps only class and rr_width/rr_height on a blocked element.
    if (!isWidget && (isField || "rr_width" in attrs)) attrs[HIDDEN_ATTR] = "";
  }
  node.childNodes?.forEach(scrubNode);
}

function scrubAttributes(attrs: Record<string, unknown>) {
  for (const name of TEXT_ATTRS) {
    const v = attrs[name];
    if (typeof v === "string") attrs[name] = redactCardNumbers(v);
  }
}

type RecordedEvent = { type: number; data: any };

/**
 * Last pass over every rrweb event before it is queued: card numbers out of text and text attributes,
 * and hidden fields tagged so the dashboard draws them as "Hidden for privacy".
 */
export function scrubEvent<T extends RecordedEvent>(event: T): T {
  const d = event.data;
  if (event.type === 2) scrubNode(d.node); // full snapshot
  if (event.type === 3 && d.source === 0) {
    // mutation
    for (const add of d.adds ?? []) scrubNode(add.node);
    for (const t of d.texts ?? [])
      if (typeof t.value === "string") t.value = redactCardNumbers(t.value);
    for (const a of d.attributes ?? []) scrubAttributes(a.attributes ?? {});
  }
  if (event.type === 3 && d.source === 5 && typeof d.text === "string")
    d.text = redactCardNumbers(d.text); // input
  return event;
}
