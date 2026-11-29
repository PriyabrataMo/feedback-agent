// The docs pages against what they describe: the CLI's commands, the widget's own words and size, and this
// environment's addresses. Each check reads the page source, so a change on either side that the other does
// not follow fails here.
import { expect, test } from "bun:test";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { commands } from "../../../packages/cli/src/commands";

const DOCS = join(import.meta.dir, "../src/app/docs");
const SDK = join(import.meta.dir, "../../../packages/sdk/src");
const page = (name: string) =>
  readFileSync(join(DOCS, name, "page.tsx"), "utf8");
const pages = readdirSync(DOCS, { withFileTypes: true })
  .filter((d) => d.isDirectory() && existsSync(join(DOCS, d.name, "page.tsx")))
  .map((d) => d.name);
const sdkText = readdirSync(SDK, { recursive: true, encoding: "utf8" })
  .filter((f) => f.endsWith(".ts"))
  .map((f) => readFileSync(join(SDK, f), "utf8"))
  .join("\n");
// Prettier and JSX wrap prose: compare with runs of whitespace as one space.
const flat = (s: string) => s.replace(/\s+/g, " ");

test("the CLI page lists every CLI command, and no command the CLI does not have", () => {
  const cli = page("cli");
  const names = commands.map((c) => c.words.join(" "));
  for (const name of names) expect(cli).toContain(`"${name}`);
  const groups = cli.slice(
    cli.indexOf("const GROUPS"),
    cli.indexOf("const EXIT ="),
  );
  const listed = [...groups.matchAll(/\[\s*"([a-z][^"]*)",\s*"/g)].map((m) =>
    m[1]
      .split(" ")
      .filter((w) => /^[a-z][a-z-]*$/.test(w))
      .join(" "),
  );
  expect(listed.length).toBeGreaterThan(30);
  for (const name of listed) expect(names).toContain(name);
});

test("examples use this environment's addresses, not production's", () => {
  // Production's addresses may appear only where a page names production itself.
  const allowed = [
    [
      "rest-api",
      '["Production", "https://api.showbugai.com", "https://app.showbugai.com"]',
    ],
    ["cli", '<C key="d">https://api.showbugai.com</C>'], // the CLI's default
    ["configuration", '<C key="d">https://showbugai.com/sdk/loader.js</C>'], // the React package's default
  ];
  for (const name of pages) {
    let text = flat(page(name));
    for (const [where, ok] of allowed)
      if (where === name) text = text.replace(ok, "");
    expect({
      name,
      hosts: text.match(/https:\/\/(api\.)?showbugai\.com/g),
    }).toEqual({
      name,
      hosts: null,
    });
  }
});

test("every widget message the troubleshooting and limits pages quote is one the widget says", () => {
  const quoted = [
    ...[...page("troubleshooting").matchAll(/title="“(.+)”"/g)].map(
      (m) => m[1],
    ),
    // The time-limit note is a second sentence the widget adds to its own.
    ...[...flat(page("limits")).matchAll(/The user sees “([^”]+)”/g)].flatMap(
      (m) => m[1].split(/(?<=\.) /),
    ),
  ].map((m) => m.replace(/’/g, "'"));
  expect(quoted.length).toBeGreaterThan(8);
  const said = (message: string) => ({
    message,
    said: sdkText.includes(message),
  });
  for (const message of quoted)
    expect(said(message)).toEqual({ message, said: true });
  expect(sdkText).toContain(">Start recording<");
  for (const name of pages)
    expect({
      name,
      start: flat(page(name)).match(/clicks? (on )?Start\b(?! recording)/g),
    }).toEqual({
      name,
      start: null,
    });
});

test("the FAQ points to the button's options, which the loader reads", () => {
  const faq = flat(page("faq"));
  expect(faq).not.toContain("Not yet");
  for (const attr of ["label", "color", "position"]) {
    expect(faq).toContain(`data-${attr}`);
    expect(sdkText).toContain(`dataset.${attr}`);
  }
});

test("the CSP prose names no origin the policy does not need, and every tracker is a processor", () => {
  expect(flat(page("install"))).not.toContain("OpenAI");
  expect(flat(page("privacy"))).toContain(
    "(Linear, GitHub Issues or your webhook)",
  );
});

const LOADER = join(import.meta.dir, "../public/sdk/loader.js");
test.skipIf(!existsSync(LOADER))(
  "the loader's stated size is its gzip size, to the kilobyte",
  () => {
    const kb = Math.round(
      Bun.gzipSync(readFileSync(LOADER), { level: 9 }).length / 1024,
    );
    for (const name of ["", "install", "faq"]) {
      const text = readFileSync(join(DOCS, name, "page.tsx"), "utf8");
      expect(
        [...text.matchAll(/loader(?:\.js)?[^.]*?about (\d+) KB/g)].map((m) =>
          Number(m[1]),
        ),
      ).toEqual(expect.arrayContaining([kb]));
      expect(text).not.toMatch(
        new RegExp(`loader(?:\\.js)?[^.]*?about (?!${kb} )\\d+ KB`),
      );
    }
  },
);

const WEB = join(import.meta.dir, "../src");
const source = (path: string) => readFileSync(join(WEB, path), "utf8");

test("the Slack docs use the dashboard's own words, and say Slack exists", () => {
  const ui = flat(
    source("components/integrations/connect.tsx") +
      source("components/integrations/destination.tsx"),
  );
  const docs = flat(page("integrations"));
  for (const words of [
    "Add Slack",
    "Webhook URL",
    "Every report",
    "Only high and critical reports",
    "Send test message",
    "Replace the webhook URL",
  ]) {
    expect(ui).toContain(words);
    expect(docs).toContain(words);
  }
  for (const name of ["integrations", "faq"])
    expect(flat(page(name))).not.toMatch(
      /no Slack integration|email only for invitations/i,
    );
});

test("every delivery message the troubleshooting page quotes is one the dashboard shows", () => {
  const said = flat(source("lib/delivery-text.ts"));
  const quoted = [
    ...flat(page("troubleshooting")).matchAll(
      /\[\s*"((?:Slack|Showbug could not reach|Not posted|The endpoint)[^"]*)"/g,
    ),
  ].map((m) => m[1].replace(/\(HTTP …\)\./, ""));
  expect(quoted.length).toBeGreaterThanOrEqual(7);
  for (const text of quoted) expect(said).toContain(text);
});

test("the notification switches the Team page lists are the dashboard's, with the API's defaults", () => {
  const view = source("components/app/views/notifications-view.tsx");
  const labels = [...view.matchAll(/label: "([^"]+)"/g)].map((m) => m[1]);
  expect(labels).toHaveLength(4);
  const api = readFileSync(
    join(import.meta.dir, "../../api/app/notifications/__init__.py"),
    "utf8",
  );
  const defaults = api.slice(api.indexOf("DEFAULTS"), api.indexOf("HIGH:"));
  const on = [...defaults.matchAll(/"(\w+)": (True|False)/g)].map(
    (m) => m[2] === "True",
  );
  const team = flat(page("team"));
  labels.forEach((label, i) => {
    expect(team).toMatch(
      new RegExp(`"${label}", "[^"]+", "${on[i] ? "On" : "Off"}"`),
    );
  });
});

test("every link to a section of another docs page names a section that page has", () => {
  const ids = new Map(
    pages.map((name) => [
      name,
      new Set([...page(name).matchAll(/\bid="([^"]+)"/g)].map((m) => m[1])),
    ]),
  );
  const broken = pages.flatMap((name) =>
    [...page(name).matchAll(/href="\/docs\/([a-z-]+)#([a-z0-9-]+)"/g)]
      .filter(([, to, anchor]) => !ids.get(to!)?.has(anchor!))
      .map(([link]) => `${name}: ${link}`),
  );
  expect(broken).toEqual([]);
});
