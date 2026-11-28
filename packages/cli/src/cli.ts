import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { Writable } from "node:stream";
import { run } from "./main";
import type { Io } from "./types";

/** One line from the terminal on stderr; `hidden` swallows the echo. */
function ask(prompt: string, hidden = false) {
  let muted = false;
  const output = new Writable({
    write(chunk, _enc, done) {
      if (!muted) process.stderr.write(chunk);
      done();
    },
  });
  const rl = createInterface({ input: process.stdin, output, terminal: true });
  return new Promise<string>((resolve) => {
    rl.once("SIGINT", () => process.exit(130));
    rl.once("close", () => resolve(""));
    rl.question(prompt, (answer) => {
      if (hidden) process.stderr.write("\n");
      resolve(answer);
      rl.close();
    });
    muted = hidden;
  });
}

/** Show a page in the default browser, if there is one. Failing is fine: the link was printed too. */
function open(url: string) {
  const [cmd, ...args] =
    process.platform === "darwin"
      ? ["open", url]
      : process.platform === "win32"
        ? ["cmd", "/c", "start", "", url]
        : ["xdg-open", url];
  try {
    spawn(cmd, args, { stdio: "ignore", detached: true })
      .on("error", () => {})
      .unref();
  } catch {
    // no browser here
  }
}

const io: Io = {
  env: process.env,
  out: (s) => void process.stdout.write(s),
  err: (s) => void process.stderr.write(s),
  tty: !!process.stdin.isTTY && !!process.stderr.isTTY,
  readStdin: async () => {
    process.stdin.setEncoding("utf8");
    let text = "";
    for await (const chunk of process.stdin) text += chunk;
    return text;
  },
  ask,
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  cwd: process.cwd(),
  now: Date.now,
  open,
};

process.stdout.on("error", () => {}); // a closed pipe, as in `showbug ... | head`
process.exitCode = await run(process.argv.slice(2), io);
