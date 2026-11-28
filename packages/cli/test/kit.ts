import { afterAll, afterEach, beforeEach, expect } from "bun:test";
import {
  mkdirSync,
  mkdtempSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Io } from "../src/commands";
import { run } from "../src/main";
import { TOKEN, fakeApi, type Seen } from "./fake-api";

export type Opts = {
  env?: Record<string, string>;
  stdin?: string;
  tty?: boolean;
  answers?: string[];
  cwd?: string;
  now?: number;
};

export const NOW = Date.parse("2026-11-29T12:00:00Z");

/**
 * One fake API and one throwaway config folder per test, for the file that calls it. `sb` runs the CLI in-process
 * against the fake: sleeps are recorded, not waited for, and browsers are recorded, not opened.
 */
export function kit() {
  const fake = fakeApi();
  let home = "";
  beforeEach(() => {
    fake.reset();
    home = mkdtempSync(join(tmpdir(), "showbug-cli-"));
  });
  afterEach(() => rmSync(home, { recursive: true, force: true }));
  afterAll(() => fake.stop());

  const config = () => join(home, "showbug", "config.json");
  const saveFile = (cfg: object) => {
    mkdirSync(join(home, "showbug"), { recursive: true });
    writeFileSync(config(), JSON.stringify(cfg));
  };

  async function sb(args: string[], o: Opts = {}) {
    const out: string[] = [];
    const err: string[] = [];
    const sleeps: number[] = [];
    const opened: string[] = [];
    const asked: { prompt: string; hidden?: boolean }[] = [];
    const io: Io = {
      env: {
        HOME: home,
        XDG_CONFIG_HOME: home,
        SHOWBUG_TOKEN: TOKEN,
        SHOWBUG_API_URL: fake.url,
        SHOWBUG_ORG: "org_1",
        ...o.env,
      },
      out: (s) => void out.push(s),
      err: (s) => void err.push(s),
      tty: !!o.tty,
      readStdin: async () => o.stdin ?? "",
      ask: async (prompt, hidden) => {
        asked.push({ prompt, hidden });
        return o.answers?.shift() ?? "";
      },
      sleep: async (ms) => void sleeps.push(ms),
      cwd: o.cwd ?? home,
      now: () => o.now ?? NOW,
      open: (url) => void opened.push(url),
    };
    const code = await run(args, io);
    const r = {
      code,
      out: out.join(""),
      err: err.join(""),
      sleeps,
      opened,
      asked,
    };
    expect(r.out + r.err).not.toContain(TOKEN); // no command may ever print the token
    return r;
  }

  return {
    fake,
    sb,
    home: () => home,
    config,
    saveFile,
    line: (s: Seen) => `${s.method} ${s.path.replace("/api/v1", "")}`,
  };
}
