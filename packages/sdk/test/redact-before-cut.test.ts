/**
 * A cut through a card number leaves its start, and the start of a card number is no card number (too few digits,
 * or the Luhn check fails), so redaction that runs after the cut lets those digits through. Every bound on captured
 * text must redact first and cut after. These tests put Luhn-valid numbers, written the ways people write them, at
 * every offset around each cut, behind filler with no digit in it, and require that no digit reaches the capture.
 */
import { afterEach, describe, expect, jest, test } from "bun:test";
import { redactCardNumbers } from "../src/privacy";
import { type Page, h, openPage } from "./fake-page";

const CARDS = [
  "4242424242424242",
  "4242 4242 4242 4242",
  "4242-4242-4242-4242",
  "3782 822463 10005", // Amex
  "6011-1111-1111-1117",
  "4000 0000 0000 0000 006", // 19 digits
  "4-0-0-0-0-0-0-0-0-0-0-0-0-0-0-0-0-0-6", // the most characters a card number can take
];

let page: Page | undefined;
const open = () => (page = openPage());
afterEach(() => {
  page?.close();
  page = undefined;
});

/** Every start from just before `cut` to just past it, so the cut falls before, inside and after `secret`. */
const startsAround = (cut: number, secret: string) =>
  Array.from(
    { length: secret.length + 3 },
    (_, i) => cut - secret.length - 1 + i,
  );

const digitsIn = (text: string) => text.match(/\d(?:[ -]?\d)*/g);

/**
 * Captures each secret at each start around `cut`, and lists what got through, so a failure shows every leak. A
 * capture returns null when nothing new was recorded: an old entry would hide a leak.
 */
async function leaks(
  cut: number,
  capture: (
    secret: string,
    start: number,
  ) => string | null | Promise<string | null>,
  secrets = CARDS,
  find = digitsIn,
): Promise<string[]> {
  const found: string[] = [];
  for (const secret of secrets)
    for (const start of startsAround(cut, secret)) {
      const text = await capture(secret, start);
      const leaked = text === null ? ["not recorded"] : find(text);
      if (leaked) found.push(`${secret} at ${start}: ${leaked.join(", ")}`);
    }
  return found;
}

/** `secret` at `start`, after a bearer token: redacting the token shrinks the text, so what follows moves up. */
const behindToken = (secret: string, start: number) =>
  `Bearer ${"t".repeat(start - 8)} ${secret} paid`;

/** A distinct name with no digit in it. */
let named = 0;
const newName = () =>
  (named++).toString(26).replace(/\d/g, (d) => "qrstuvwxyz"[Number(d)]);

/** The text recorded for a click on a button holding `text`. */
function clickText(p: Page, text: string): string | null {
  const id = `pay-${newName()}`;
  p.click(h("button", { id }, text));
  const click = p.getContext().clicks.at(-1);
  return click?.selector === `button#${id}` ? click.text : null;
}

/** The message recorded for what `log` sends to the console. */
function message(p: Page, log: () => void): string | null {
  const before = p.diagnostics.length;
  log();
  return p.diagnostics.length > before
    ? p.getContext().consoleLogs.at(-1)!.message
    : null;
}

/** The route change recorded for going to `url` on the distinct `page`, once nav.ts has read the title. */
function navigate(p: Page, url: string, page = url) {
  jest.useFakeTimers();
  try {
    history.pushState({}, "", url);
    jest.advanceTimersByTime(150); // nav.ts reads the title 100ms after the route changes
  } finally {
    jest.useRealTimers();
  }
  const entry = p.getContext().navigations.at(-1);
  return entry?.url.startsWith(page) ? entry : null;
}

test("the numbers are card numbers: written whole, each one is redacted", () => {
  for (const card of CARDS)
    expect(redactCardNumbers(`x${card}y`)).toBe("x[REDACTED]y");
});

describe("click text, cut to 60 characters", () => {
  test("a card number across the cut leaves no digit", async () => {
    const p = open();
    const capture = (card: string, start: number) =>
      clickText(p, `${"x".repeat(start)}${card} paid`);
    expect(await leaks(60, capture)).toEqual([]);
  });

  test("nor one cut at the end of what redaction reads, when redaction shrinks the text before it", async () => {
    const p = open();
    const capture = (card: string, start: number) =>
      clickText(p, behindToken(card, start));
    expect(await leaks(4000, capture)).toEqual([]);
  });
});

describe("console messages, cut to 1,000 characters", () => {
  test("a card number across the cut leaves no digit, in a message or in a string inside a value", async () => {
    const p = open();
    const text = (card: string, start: number) =>
      `${"x".repeat(start)}${card} paid`;
    // In a string inside a value, after `["`: the message's cut falls at its 998th character, and a cut of the
    // string itself at 1,000 would fall here too.
    const ways = {
      message: (card: string, start: number) =>
        message(p, () => console.log(text(card, start))),
      value: (card: string, start: number) =>
        message(p, () => console.log([text(card, start)])),
    };
    expect({
      message: await leaks(1000, ways.message),
      value: await leaks(1000, ways.value),
    }).toEqual({ message: [], value: [] });
  });

  test("nor one cut at the end of what redaction reads: in a message, a value, an error's stack or an uncaught error", async () => {
    const p = open();
    const ways: Record<string, (card: string, start: number) => string | null> =
      {
        message: (card, start) =>
          message(p, () => console.log(behindToken(card, start))),
        // After `["`: what redaction reads ends at the string's 3,998th character; the string itself is cut past it.
        value: (card, start) =>
          message(p, () => console.log([behindToken(card, start - 2)])),
        stack: (card, start) => {
          const error = new Error(behindToken(card, start - "Error: ".length));
          // The frames that follow the first line have line numbers.
          return message(p, () => console.error(error))?.split("\n")[0] ?? null;
        },
        uncaught: (card, start) => {
          const event = new ErrorEvent("error", {
            message: behindToken(card, start),
            filename: "https://shop.example/app.js",
            lineno: 7,
          });
          const text = message(p, () => dispatchEvent(event));
          return text?.split(" (https://shop.example/app.js:")[0] ?? null;
        },
      };
    const found: Record<string, string[]> = {};
    for (const [way, capture] of Object.entries(ways))
      found[way] = await leaks(4000, capture);
    expect(found).toEqual({ message: [], value: [], stack: [], uncaught: [] });
  });

  test("only what the window's end cuts is dropped: a text that fits keeps its last digits", () => {
    const p = open();
    const text = (length: number) => {
      const end = " order 42";
      return `Bearer ${"t".repeat(length - "Bearer ".length - end.length)}${end}`;
    };
    console.log(text(4000));
    console.log(text(4001));
    expect(p.getContext().consoleLogs.map((e) => e.message)).toEqual([
      "[REDACTED] order 42",
      "[REDACTED] order ", // the window ends after "order 4"
    ]);
  });

  test("and what is left of a JWT or an email cut there is dropped too", async () => {
    const p = open();
    const capture = (secret: string, start: number) =>
      message(p, () => console.log(behindToken(secret, start)));
    const jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJqYW5lIn0.c2lnbmF0dXJl";
    const email = "jane.doe+qa@mail.example.co.uk";
    expect({
      jwt: await leaks(4000, capture, [jwt], (text) =>
        text.match(/eyJ[\w.-]*/g),
      ),
      email: await leaks(4000, capture, [email], (text) =>
        text.match(/[\w.+-]*@[\w.-]*/g),
      ),
    }).toEqual({ jwt: [], email: [] });
  });
});

describe("navigation titles, cut to 120 characters", () => {
  test("a card number in the title leaves no digit, wherever the cut falls", async () => {
    const p = open();
    const capture = (card: string, start: number) => {
      p.document.title = `${"x".repeat(start)}${card} paid`;
      return (
        navigate(p, `https://shop.example/page-${newName()}`)?.title ?? null
      );
    };
    expect(await leaks(120, capture)).toEqual([]);
  });
});

describe("addresses, cut to 300 characters once masked", () => {
  // A space in an address is sent as %20, so only the numbers written without one.
  const unspaced = CARDS.filter((card) => !card.includes(" "));
  /** A distinct page, and an address on it that puts `card` at `start` once masked. */
  const address = (card: string, start: number) => {
    const page = `https://shop.example/page-${newName()}-`;
    return {
      page,
      url: `${page}${"x".repeat(start - page.length)}${card}/paid`,
    };
  };

  test("a card number across the cut leaves no digit in a request's address", async () => {
    const p = open();
    const capture = async (card: string, start: number) => {
      const { page, url } = address(card, start);
      await fetch(url);
      const entry = p.getContext().networkRequests.at(-1);
      return entry?.url.startsWith(page) ? entry.url : null;
    };
    expect(await leaks(300, capture, unspaced)).toEqual([]);
  });

  test("nor in a route change's addresses", async () => {
    const p = open();
    const capture = (card: string, start: number) => {
      const { page, url } = address(card, start);
      const entry = navigate(p, url, page);
      return entry && `${entry.from} ${entry.url}`;
    };
    expect(await leaks(300, capture, unspaced)).toEqual([]);
  });
});
