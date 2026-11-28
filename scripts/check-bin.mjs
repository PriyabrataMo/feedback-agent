// Fails unless each file named on the command line is a runnable bin: it starts with a node shebang and is
// executable. A package's `prepack` runs it after the build, so a tarball that `npx` cannot start is never made.
// Usage: node check-bin.mjs <file>...
import { readFileSync, statSync } from "node:fs";

let failed = false;
for (const file of process.argv.slice(2)) {
  let problem = "";
  try {
    const first = readFileSync(file, "utf8").split("\n", 1)[0];
    if (first !== "#!/usr/bin/env node")
      problem = `starts with ${JSON.stringify(first.slice(0, 40))}, not "#!/usr/bin/env node"`;
    // Windows has no exec bit to check; the tarball is made on Linux.
    else if (process.platform !== "win32" && (statSync(file).mode & 0o111) === 0)
      problem = "is not executable (the build must chmod +x it)";
  } catch (error) {
    problem = `cannot be read (${error.code ?? error.message}): build first`;
  }
  if (problem) {
    console.error(`check-bin: ${file} ${problem}`);
    failed = true;
  }
}
process.exit(failed ? 1 : 0);
