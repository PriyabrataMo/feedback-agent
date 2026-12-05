import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "bun:test";
import { cn } from "../src/lib/cn";

const SIZES = [
  "display",
  "title",
  "body",
  "body-lg",
  "label",
  "caption",
  "mono",
];

test("a type-scale size survives a text colour in the same merge", () => {
  for (const size of SIZES) {
    expect(cn(`text-${size} font-semibold`, "text-muted-foreground")).toBe(
      `text-${size} font-semibold text-muted-foreground`,
    );
  }
  // The Lozenge: its size and its tone's colour, both kept.
  expect(cn("h-5 text-caption", "bg-lz-green text-lz-green-fg")).toBe(
    "h-5 text-caption bg-lz-green text-lz-green-fg",
  );
});

test("a later size still replaces an earlier one", () => {
  expect(cn("text-body", "text-caption")).toBe("text-caption");
  expect(cn("text-sm", "text-label")).toBe("text-label");
  expect(cn("text-title", "text-lg")).toBe("text-lg");
});

test("every size in globals.css is one cn knows", () => {
  const css = readFileSync(
    join(import.meta.dir, "../src/app/globals.css"),
    "utf8",
  );
  const declared = [...css.matchAll(/^\s*--text-([a-z-]+):/gm)]
    .map((m) => m[1]!)
    .filter((name) => !name.endsWith("-line-height"));
  expect(declared.sort()).toEqual([...SIZES].sort());
});
