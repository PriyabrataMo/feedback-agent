import { describe, expect, test } from "bun:test";
import { unifiedDiff } from "../src/diff";

const lines = (...l: string[]) => `${l.join("\n")}\n`;

describe("unified diff", () => {
  test("equal texts have no diff", () => {
    expect(unifiedDiff("a.txt", "x\ny\n", "x\ny\n")).toBe("");
  });

  test("an insertion shows three lines of context and counts them", () => {
    const before = lines("a", "b", "c", "d", "e", "f", "g");
    const after = lines("a", "b", "c", "X", "d", "e", "f", "g");
    expect(unifiedDiff("f.txt", before, after)).toBe(
      [
        "--- a/f.txt",
        "+++ b/f.txt",
        "@@ -1,6 +1,7 @@",
        " a",
        " b",
        " c",
        "+X",
        " d",
        " e",
        " f",
      ].join("\n"),
    );
  });

  test("a changed line is shown removed, then added", () => {
    expect(unifiedDiff("f", lines("a", "old", "c"), lines("a", "new", "c"))).toBe(
      ["--- a/f", "+++ b/f", "@@ -1,3 +1,3 @@", " a", "-old", "+new", " c"].join("\n"),
    );
  });

  test("a new file is diffed against /dev/null", () => {
    expect(unifiedDiff(".env.local", undefined, "A=1\n")).toBe(
      ["--- /dev/null", "+++ b/.env.local", "@@ -0,0 +1 @@", "+A=1"].join("\n"),
    );
  });

  test("no context shows only the changed lines (for files that may hold secrets)", () => {
    const before = lines("SECRET=1", "OTHER=2");
    const after = lines("SECRET=1", "OTHER=2", "NEXT_PUBLIC_SHOWBUG_KEY=pk_x");
    const diff = unifiedDiff(".env.local", before, after, 0);
    expect(diff).toContain("+NEXT_PUBLIC_SHOWBUG_KEY=pk_x");
    expect(diff).not.toContain("SECRET");
    expect(diff).not.toContain("OTHER");
  });

  test("changes far apart make two hunks; changes close together make one", () => {
    const base = Array.from({ length: 30 }, (_, i) => `line ${i}`);
    const far = [...base];
    far[2] = "changed 2";
    far[25] = "changed 25";
    expect(
      unifiedDiff("f", lines(...base), lines(...far)).match(/^@@/gm),
    ).toHaveLength(2);
    const near = [...base];
    near[10] = "changed 10";
    near[13] = "changed 13";
    expect(
      unifiedDiff("f", lines(...base), lines(...near)).match(/^@@/gm),
    ).toHaveLength(1);
  });

  test("windows line endings do not make every line a change", () => {
    const diff = unifiedDiff("f", "a\r\nb\r\n", "a\r\nX\r\nb\r\n");
    expect(diff).toContain("+X");
    expect(diff).not.toContain("-a");
    expect(diff).not.toContain("-b");
  });

  test("removed lines come before added ones", () => {
    const diff = unifiedDiff("f", lines("a", "b", "c"), lines("a", "x", "y", "c"));
    expect(diff.indexOf("-b")).toBeLessThan(diff.indexOf("+x"));
  });
});
