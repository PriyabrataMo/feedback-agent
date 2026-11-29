/**
 * Just enough of a browser page for the context collector (src/context.ts), since bun has no DOM: window,
 * location, history, document.title, fetch, XMLHttpRequest and Element (closest, matches and querySelector over
 * a strict selector matcher). openPage() makes a fresh page and installs a collector on it; close() puts every
 * global back, drops the collector's navigation subscription and removes the listeners it added, so no patch
 * outlives a test or leaks into another test file (bun runs every file in one process).
 */
import { spyOn } from "bun:test";
import { installContextCollector, subscribeDiagnostics } from "../src/context";
import * as nav from "../src/nav";
import type { DiagnosticEvent, PageContext } from "../src/types";

// ---------------------------------------------------------------------------------------------------------------
// Selectors. Only the forms the SDK uses are understood (tag names, [attr], [attr=v], [attr="v" i], :not(...) and
// comma lists); anything else throws, so a new selector in the SDK fails these tests instead of silently matching.

type AttrTest = { name: string; value: string | null; insensitive: boolean };
type Compound = { tag: string | null; attrs: AttrTest[]; not: Compound[] };

const unsupported = (selector: string): never => {
  throw new Error(
    `the fake DOM does not understand the selector ${JSON.stringify(selector)}`,
  );
};

/** Splits on the commas that separate selectors, not those inside [...], (...) or quotes. */
function splitList(list: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let quote: string | null = null;
  let start = 0;
  for (let i = 0; i < list.length; i++) {
    const c = list[i];
    if (quote) {
      if (c === quote) quote = null;
    } else if (c === '"' || c === "'") quote = c;
    else if (c === "[" || c === "(") depth++;
    else if (c === "]" || c === ")") depth--;
    else if (c === "," && depth === 0) {
      parts.push(list.slice(start, i));
      start = i + 1;
    }
  }
  parts.push(list.slice(start));
  return parts.map((part) => part.trim());
}

const TAG = /^[A-Za-z][\w-]*/;
const ATTR =
  /^\[\s*([A-Za-z_][\w-]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([\w-]+))\s*(i)?\s*)?\]/;

function parseCompound(source: string): Compound {
  const out: Compound = { tag: null, attrs: [], not: [] };
  let rest = source;
  const tag = TAG.exec(rest);
  if (tag) {
    out.tag = tag[0].toLowerCase();
    rest = rest.slice(tag[0].length);
  }
  while (rest) {
    const attr = ATTR.exec(rest);
    if (attr) {
      out.attrs.push({
        name: attr[1].toLowerCase(),
        value: attr[2] ?? attr[3] ?? attr[4] ?? null,
        insensitive: attr[5] === "i",
      });
      rest = rest.slice(attr[0].length);
      continue;
    }
    if (rest.startsWith(":not(")) {
      let depth = 0;
      let end = -1;
      for (let i = 4; i < rest.length && end < 0; i++) {
        if (rest[i] === "(") depth++;
        else if (rest[i] === ")" && --depth === 0) end = i;
      }
      const inner = end < 0 ? [] : splitList(rest.slice(5, end));
      if (inner.length !== 1) unsupported(source);
      out.not.push(parseCompound(inner[0]));
      rest = rest.slice(end + 1);
      continue;
    }
    unsupported(source);
  }
  if (!out.tag && out.attrs.length === 0 && out.not.length === 0)
    unsupported(source);
  return out;
}

export function parseSelectors(list: string): Compound[] {
  return splitList(list).map(parseCompound);
}

function matchesCompound(el: FakeElement, c: Compound): boolean {
  if (c.tag && el.tagName.toLowerCase() !== c.tag) return false;
  for (const a of c.attrs) {
    const value = el.getAttribute(a.name);
    if (value === null) return false;
    if (a.value === null) continue;
    if (
      a.insensitive
        ? value.toLowerCase() !== a.value.toLowerCase()
        : value !== a.value
    )
      return false;
  }
  return c.not.every((n) => !matchesCompound(el, n));
}

export class FakeElement {
  /** Every selector code under test asked about, so a test can pin them. */
  static readonly asked = new Set<string>();

  readonly tagName: string;
  parentElement: FakeElement | null = null;
  readonly childNodes: (FakeElement | string)[];
  private readonly attributes: Map<string, string>;

  constructor(
    tag: string,
    attrs: Record<string, string> = {},
    children: (FakeElement | string)[] = [],
  ) {
    this.tagName = tag.toUpperCase();
    this.attributes = new Map(
      Object.entries(attrs).map(([name, value]) => [name.toLowerCase(), value]),
    );
    this.childNodes = children;
    for (const child of children)
      if (typeof child !== "string") child.parentElement = this;
  }

  get id(): string {
    return this.attributes.get("id") ?? "";
  }

  get textContent(): string {
    return this.childNodes
      .map((child) => (typeof child === "string" ? child : child.textContent))
      .join("");
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name.toLowerCase()) ?? null;
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name.toLowerCase());
  }

  matches(selectors: string): boolean {
    FakeElement.asked.add(selectors);
    return parseSelectors(selectors).some((c) => matchesCompound(this, c));
  }

  closest(selectors: string): FakeElement | null {
    FakeElement.asked.add(selectors);
    const list = parseSelectors(selectors);
    for (let node: FakeElement | null = this; node; node = node.parentElement)
      if (list.some((c) => matchesCompound(node!, c))) return node;
    return null;
  }

  querySelector(selectors: string): FakeElement | null {
    FakeElement.asked.add(selectors);
    const list = parseSelectors(selectors);
    const walk = (el: FakeElement): FakeElement | null => {
      for (const child of el.childNodes) {
        if (typeof child === "string") continue;
        if (list.some((c) => matchesCompound(child, c))) return child;
        const found = walk(child);
        if (found) return found;
      }
      return null;
    };
    return walk(this);
  }
}

/** h("button", { id: "save" }, "Save") builds an element; children get their parentElement. */
export const h = (
  tag: string,
  attrs: Record<string, string> = {},
  ...children: (FakeElement | string)[]
) => new FakeElement(tag, attrs, children);

// ---------------------------------------------------------------------------------------------------------------
// XMLHttpRequest: open/send are recorded, finish() is the response arriving.

export interface FakeXhr extends EventTarget {
  status: number;
  opened: unknown[] | null;
  sent: unknown[][];
  /** Thrown by the next send(), as a browser throws for a bad state or a failed synchronous request. */
  failSend: unknown;
  open(...args: unknown[]): void;
  send(...args: unknown[]): void;
  finish(status: number): void;
}

function makeXhrClass() {
  return class extends EventTarget implements FakeXhr {
    status = 0;
    opened: unknown[] | null = null;
    sent: unknown[][] = [];
    failSend: unknown = null;
    open(...args: unknown[]) {
      this.opened = args;
    }
    send(...args: unknown[]) {
      if (!this.opened)
        throw new DOMException(
          "The object's state must be OPENED.",
          "InvalidStateError",
        );
      this.sent.push(args);
      if (this.failSend) throw this.failSend;
    }
    finish(status: number) {
      this.status = status;
      this.dispatchEvent(new Event("loadend"));
    }
  };
}

// ---------------------------------------------------------------------------------------------------------------
// The page.

export const LEVELS = ["debug", "log", "info", "warn", "error"] as const;
export type Level = (typeof LEVELS)[number];

type FetchHandler = (
  input: unknown,
  init: unknown,
) => Response | Promise<Response>;
type Listener = {
  type: string;
  listener: EventListenerOrEventListenerObject;
  options: unknown;
};

export type Page = {
  location: { href: string };
  document: { title: string };
  history: {
    pushState(state: unknown, title: string, url?: string | URL | null): void;
    replaceState(
      state: unknown,
      title: string,
      url?: string | URL | null,
    ): void;
  };
  /** What the page's own console was called with, per level: the collector must still pass every call on. */
  host: Record<Level, unknown[][]>;
  /** Calls that reached the page's fetch through the collector's wrapper. */
  fetched: { input: unknown; init: unknown }[];
  /** How the page's fetch answers from now on (by default 200 with no body). */
  respond(handler: FetchHandler): void;
  /** Every address the collector asked the own-request predicate about. */
  askedOwn: string[];
  /** The own-request predicate; tests may swap it at any time. */
  own: (url: string) => boolean;
  /** The listeners the collector added to window, with their options. */
  listeners: Listener[];
  /** A click whose target is `target`, dispatched at window like a real one reaching the capture phase. */
  click(target: unknown): void;
  newXhr(): FakeXhr;
  getContext: () => PageContext;
  /** Everything emitted to diagnostics subscribers since the page opened. */
  diagnostics: DiagnosticEvent[];
  close(): void;
};

const GLOBALS = [
  "window",
  "location",
  "history",
  "document",
  "XMLHttpRequest",
  "Element",
] as const;

export function openPage(
  options: { href?: string; own?: (url: string) => boolean } = {},
): Page {
  const g = globalThis as Record<string, unknown>;
  const saved = new Map(
    GLOBALS.map((name) => [
      name,
      Object.getOwnPropertyDescriptor(globalThis, name),
    ]),
  );
  const savedConsole = LEVELS.map((level) => [level, console[level]] as const);
  const savedFetch = globalThis.fetch;
  const savedAdd = globalThis.addEventListener;

  const location = {
    href:
      options.href ?? "https://shop.example/checkout?coupon=SAVE10#/pay?step=2",
  };
  const go = (url?: string | URL | null) => {
    if (url != null) location.href = new URL(String(url), location.href).href;
  };
  const history = {
    pushState: (_state: unknown, _title: string, url?: string | URL | null) =>
      go(url),
    replaceState: (
      _state: unknown,
      _title: string,
      url?: string | URL | null,
    ) => go(url),
  };
  const document = { title: "Checkout" };
  const Xhr = makeXhrClass();

  const host = {} as Record<Level, unknown[][]>;
  for (const level of LEVELS) {
    host[level] = [];
    console[level] = (...args: unknown[]) => host[level].push(args);
  }

  const fetched: Page["fetched"] = [];
  let handler: FetchHandler = () => new Response(null, { status: 200 });
  globalThis.fetch = (async (input: unknown, init: unknown) => {
    fetched.push({ input, init });
    return handler(input, init);
  }) as unknown as typeof fetch;

  Object.assign(g, {
    window: globalThis,
    location,
    history,
    document,
    XMLHttpRequest: Xhr,
    Element: FakeElement,
  });

  const listeners: Listener[] = [];
  globalThis.addEventListener = ((
    type: string,
    listener: EventListenerOrEventListenerObject,
    opts?: unknown,
  ) => {
    listeners.push({ type, listener, options: opts });
    savedAdd.call(globalThis, type, listener, opts as AddEventListenerOptions);
  }) as typeof addEventListener;

  const navUnsubscribes: (() => void)[] = [];
  const subscribe = nav.subscribeNavigation;
  const spy = spyOn(nav, "subscribeNavigation").mockImplementation(
    (listener) => {
      const unsubscribe = subscribe(listener);
      navUnsubscribes.push(unsubscribe);
      return unsubscribe;
    },
  );

  const page: Page = {
    location,
    document,
    history,
    host,
    fetched,
    respond: (next) => {
      handler = next;
    },
    askedOwn: [],
    own: options.own ?? (() => false),
    listeners,
    click(target) {
      const event = new Event("click", { bubbles: true, cancelable: true });
      Object.defineProperty(event, "target", { value: target });
      dispatchEvent(event);
    },
    newXhr: () => new Xhr(),
    getContext: () => {
      throw new Error("not installed");
    },
    diagnostics: [],
    close() {
      unsubscribeDiagnostics();
      for (const unsubscribe of navUnsubscribes.splice(0)) unsubscribe();
      for (const { type, listener, options: opts } of listeners.splice(0))
        removeEventListener(type, listener, opts as EventListenerOptions);
      for (const [level, original] of savedConsole) console[level] = original;
      globalThis.fetch = savedFetch;
      globalThis.addEventListener = savedAdd;
      for (const [name, descriptor] of saved) {
        if (descriptor) Object.defineProperty(globalThis, name, descriptor);
        else delete g[name];
      }
    },
  };
  try {
    page.getContext = installContextCollector((url) => {
      page.askedOwn.push(url);
      return page.own(url);
    });
  } finally {
    spy.mockRestore();
  }
  const unsubscribeDiagnostics = subscribeDiagnostics((event) =>
    page.diagnostics.push(event),
  );
  return page;
}

/** Navigation entries are reported once the title has had time to settle (nav.ts waits 100ms). */
export const settle = () => Bun.sleep(150);
