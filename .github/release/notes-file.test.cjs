// node --test .github/release/notes-file.test.cjs
const test = require("node:test");
const assert = require("node:assert/strict");
const { mkdtempSync, readFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const plugin = require("./notes-file.cjs");

const { nextIndex, notesFile } = plugin._internal;
const d = new Date("2026-11-29T10:00:00Z");

test("the release file has a title and the notes as they are", () => {
  assert.equal(notesFile("v0.1.0", "## Features\n\n* a\n"), "# v0.1.0\n\n## Features\n\n* a\n");
});

test("the index puts the newest release first and keeps the others", () => {
  const first = nextIndex("", "v0.1.0", d);
  const second = nextIndex(first, "v0.2.0", new Date("2026-12-01T00:00:00Z"));
  const lines = second.split("\n").filter((l) => l.startsWith("- ["));
  assert.deepEqual(lines, ["- [v0.2.0](./v0.2.0.md) (2026-12-01)", "- [v0.1.0](./v0.1.0.md) (2026-11-29)"]);
});

test("a re-run for the same tag does not list it twice", () => {
  const once = nextIndex("", "v0.1.0", d);
  assert.equal(nextIndex(once, "v0.1.0", d), once);
});

test("prepare writes both files", () => {
  const cwd = mkdtempSync(path.join(tmpdir(), "notes-"));
  const logs = [];
  plugin.prepare({}, { cwd, nextRelease: { gitTag: "v0.1.0", notes: "## Bug Fixes\n\n* b" }, logger: { log: (...a) => logs.push(a) } });
  assert.match(readFileSync(path.join(cwd, "releases", "v0.1.0.md"), "utf8"), /^# v0\.1\.0\n\n## Bug Fixes\n\n\* b\n$/);
  assert.match(readFileSync(path.join(cwd, "releases", "README.md"), "utf8"), /^# Releases\n[\s\S]*- \[v0\.1\.0\]\(\.\/v0\.1\.0\.md\)/);
  assert.equal(logs.length, 1);
});
