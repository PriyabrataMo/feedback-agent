// semantic-release plugin. In the `prepare` step it writes the release's notes to releases/<tag>.md and keeps
// releases/README.md as a newest-first index; @semantic-release/git then commits both to main, and the tag is
// put on that commit, so the build prod deploys carries its own notes. A run that releases nothing never gets here.
const { mkdirSync, readFileSync, writeFileSync, existsSync } = require("node:fs");
const path = require("node:path");

const INDEX_HEADER = "# Releases\n\nOne file per release, newest first. Written by the release job (`.github/release/notes-file.cjs`); don't edit by hand.\n\n";

function day(date) {
  return (date ?? new Date()).toISOString().slice(0, 10);
}

/** The index line for one release. */
function indexLine(tag, date) {
  return `- [${tag}](./${tag}.md) (${day(date)})`;
}

/** The index with this release first; a re-run for the same tag does not add it twice. */
function nextIndex(current, tag, date) {
  const lines = (current ?? "")
    .split("\n")
    .filter((line) => line.startsWith("- [") && !line.startsWith(`- [${tag}]`));
  return `${INDEX_HEADER}${[indexLine(tag, date), ...lines].join("\n")}\n`;
}

/** The release file: a title, then the generated notes as they are (their own heading carries the date and the compare link). */
function notesFile(tag, notes) {
  return `# ${tag}\n\n${(notes ?? "").trim()}\n`;
}

module.exports = {
  prepare(_pluginConfig, { nextRelease, cwd, logger }) {
    const dir = path.join(cwd, "releases");
    mkdirSync(dir, { recursive: true });
    const tag = nextRelease.gitTag;
    writeFileSync(path.join(dir, `${tag}.md`), notesFile(tag, nextRelease.notes));
    const index = path.join(dir, "README.md");
    writeFileSync(index, nextIndex(existsSync(index) ? readFileSync(index, "utf8") : "", tag));
    logger.log("Wrote releases/%s.md and updated releases/README.md", tag);
  },
  // For the test.
  _internal: { nextIndex, notesFile },
};
