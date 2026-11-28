/**
 * Privacy rules shared by the DOM replay, the video and the diagnostics.
 * Site owners mark elements with data-showbug-mask (text hidden), data-showbug-block (replaced by a box)
 * and data-showbug-unmask (a form field or editor shown as typed). data-private is the older name for block.
 * All of this runs in the browser: the server cannot re-mask DOM events or video.
 */

export const BLOCK_SELECTOR = "[data-showbug-block],[data-private]";
/**
 * An editor holds what the user types, so it is masked like a form field (data-showbug-unmask opts out).
 * A flat list rather than :is(), because the loader also runs this selector on every click.
 */
export const EDITABLE_SELECTOR = ['""', '"true" i', '"plaintext-only" i']
  .map((value) => `[contenteditable=${value}]:not([data-showbug-unmask])`)
  .join(",");
export const MASK_TEXT_SELECTOR = `[data-showbug-mask],${EDITABLE_SELECTOR}`;
/**
 * rrweb's maskAllInputs list, plus the two types it leaves out: hidden inputs hold tokens and file inputs
 * hold file names. As maskInputOptions it also covers input events and attribute changes, not just snapshots.
 */
export const MASK_INPUT_OPTIONS = {
  color: true,
  date: true,
  "datetime-local": true,
  email: true,
  month: true,
  number: true,
  range: true,
  search: true,
  tel: true,
  text: true,
  time: true,
  url: true,
  week: true,
  textarea: true,
  select: true,
  password: true,
  hidden: true,
  file: true,
};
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
type AttrReader = (name: string) => string | null | undefined;

/**
 * How a form field is recorded. `attr` reads an attribute (from a live element or a serialized rrweb node).
 * - secret: card, password and one-time-code fields, hidden inputs (tokens), and names/ids like card, cvv,
 *   iban, ssn, pan. Hidden in the replay (even the length) and covered in the video. data-showbug-unmask
 *   lifts only the name/id guess.
 * - masked: every other field. Stars in the replay; covered in the video unless it is a plain control
 *   (see coveredInVideo).
 * - shown: data-showbug-unmask.
 */
export function fieldPrivacy(attr: AttrReader): FieldPrivacy {
  if (
    ["password", "hidden"].includes(attr("type")?.toLowerCase() ?? "") ||
    ALWAYS_SECRET_AUTOCOMPLETE.test(attr("autocomplete") ?? "")
  )
    return "secret";
  if (attr("data-showbug-unmask") != null) return "shown";
  const named = `${attr("name") ?? ""} ${attr("id") ?? ""}`;
  return words(named).some((w) => SECRET_TOKEN.test(w)) ? "secret" : "masked";
}

/** Inputs that hold no typed text (a checkbox's value is a label, not user data), so their box stays visible. */
const PLAIN_INPUT_TYPES = new Set([
  "checkbox",
  "radio",
  "button",
  "submit",
  "reset",
  "image",
  "range",
  "color",
]);

/**
 * Whether a form control is painted over in the video: every control that can hold typed text, so an OTP,
 * a PIN, an API key or a "show password" toggle (type=text) is covered with no name to guess. Not covered:
 * plain controls and data-showbug-unmask fields (those still lose a card number, see mask-video.ts).
 */
export function coveredInVideo(tag: string, attr: AttrReader): boolean {
  const privacy = fieldPrivacy(attr);
  if (privacy !== "masked") return privacy === "secret";
  return !(
    tag === "input" && PLAIN_INPUT_TYPES.has(attr("type")?.toLowerCase() ?? "")
  );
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
  id?: number;
  type: number;
  tagName?: string;
  textContent?: string;
  attributes?: Record<string, unknown>;
  childNodes?: SerializedNode[];
};

/** A page's anti-forgery token sits in <meta content>, which is not an input, so rrweb records it as is. */
const SECRET_META = /csrf|xsrf|token|nonce|secret/i;
/** Ids of the recorded secret <meta> nodes, so a later change to their content is blanked too. Reset by each full snapshot. */
const secretMetas = new Set<number>();

function scrubNode(node: SerializedNode, maskAllText: boolean) {
  if (typeof node.textContent === "string")
    node.textContent = redactCardNumbers(node.textContent);
  const attrs = node.attributes;
  if (attrs) {
    scrubAttributes(attrs, maskAllText);
    if (node.tagName === "meta" && SECRET_META.test(String(attrs.name ?? ""))) {
      attrs.content = "";
      if (node.id !== undefined) secretMetas.add(node.id);
    }
    const isWidget = String(attrs.class ?? "").includes(WIDGET_CLASS);
    const isField =
      FORM_TAGS.has(node.tagName ?? "") &&
      fieldPrivacy((n) => attrs[n] as string | undefined) !== "shown";
    // rrweb keeps only class and rr_width/rr_height on a blocked element.
    if (!isWidget && (isField || "rr_width" in attrs)) attrs[HIDDEN_ATTR] = "";
  }
  node.childNodes?.forEach((child) => scrubNode(child, maskAllText));
}

/**
 * Card numbers out of the attributes that carry text. With maskAllText the text is hidden outright, except
 * `value`, which is also a number on <li>, <progress> and <meter> and is masked per input by rrweb.
 */
function scrubAttributes(attrs: Record<string, unknown>, maskAllText: boolean) {
  for (const name of TEXT_ATTRS) {
    const v = attrs[name];
    if (typeof v !== "string") continue;
    attrs[name] =
      maskAllText && name !== "value"
        ? v.replace(/\S/g, "*")
        : redactCardNumbers(v);
  }
}

type RecordedEvent = { type: number; data: any };

/**
 * Last pass over every rrweb event before it is queued: card numbers out of text and text attributes,
 * secret <meta> content blanked, and hidden fields tagged so the dashboard draws them as "Hidden for
 * privacy". `maskAllText` also hides the text attributes (rrweb hides the text nodes themselves).
 */
export function scrubEvent<T extends RecordedEvent>(
  event: T,
  { maskAllText = false } = {},
): T {
  const d = event.data;
  if (event.type === 2) {
    // full snapshot
    secretMetas.clear();
    scrubNode(d.node, maskAllText);
  }
  if (event.type === 3 && d.source === 0) {
    // mutation
    for (const add of d.adds ?? []) scrubNode(add.node, maskAllText);
    for (const t of d.texts ?? [])
      if (typeof t.value === "string") t.value = redactCardNumbers(t.value);
    for (const a of d.attributes ?? []) {
      const attrs = a.attributes ?? {};
      scrubAttributes(attrs, maskAllText);
      if (secretMetas.has(a.id) && typeof attrs.content === "string")
        attrs.content = "";
    }
  }
  if (event.type === 3 && d.source === 5 && typeof d.text === "string")
    d.text = redactCardNumbers(d.text); // input
  return event;
}
