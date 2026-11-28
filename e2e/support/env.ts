import { randomBytes } from "node:crypto";
import path from "node:path";

const port = (name: string, fallback: number) =>
  Number(process.env[name] ?? fallback);

export const WEB_PORT = port("E2E_WEB_PORT", 3115);
export const API_PORT = port("E2E_API_PORT", 8115);
export const MONGO_PORT = port("E2E_MONGO_PORT", 27115);

/** Without BASE_URL the suite starts its own stack (playwright.config.ts). With it, it runs against one that is up. */
export const OWN_STACK = !process.env.BASE_URL;
if (!OWN_STACK && !process.env.API_URL)
  throw new Error("API_URL is required together with BASE_URL");

export const BASE_URL = (
  process.env.BASE_URL ?? `http://127.0.0.1:${WEB_PORT}`
).replace(/\/$/, "");
export const API_URL = (
  process.env.API_URL ?? `http://127.0.0.1:${API_PORT}`
).replace(/\/$/, "");
export const API = `${API_URL}/api/v1`;

/**
 * A stack that is local and disposable: fresh accounts per test, a database to reach into, an API that can call back
 * to this machine. The suite's own stack is one; so is one you start yourself and mark with E2E_LOCAL=1.
 * Tests that need that are tagged @local and are skipped everywhere else.
 */
export const LOCAL = OWN_STACK || process.env.E2E_LOCAL === "1";

/** Direct database access, for what no public route can do (backdating a session). Only a disposable stack has it. */
export const MONGODB_URI =
  process.env.E2E_MONGODB_URI ??
  (OWN_STACK ? `mongodb://127.0.0.1:${MONGO_PORT}/?replicaSet=rs0` : undefined);
export const DB_NAME = process.env.E2E_MONGODB_DB ?? "showbug_e2e";

/**
 * The single-account demo sign-in. The throwaway local stack defines it; another environment supplies its own.
 * Deployed environments keep dev sign-in off, so there the suite signs in with this account.
 */
// The suite's own stack gets a fresh random password per run, so none is committed. It is set in the
// environment by the first process that loads this file (the Playwright runner), and its workers inherit it.
if (OWN_STACK && !process.env.E2E_DEMO_PASSWORD)
  process.env.E2E_DEMO_PASSWORD = randomBytes(18).toString("base64url");
export const DEMO = {
  email:
    process.env.E2E_DEMO_EMAIL ?? (OWN_STACK ? "e2e-demo@showbug.test" : ""),
  password: process.env.E2E_DEMO_PASSWORD ?? "",
};

/**
 * The UX fixes (a "Manage tokens" link on Settings, "Connect a tracker" in the ticket panel, the stored-chunks line
 * under the raw data, and tidying a pasted origin) ship in a pull request of their own. Three specs check them. Until
 * then those specs check what the pages do today; the fixes' pull request sets this to true, which restores the
 * checks as they were written, and deletes the `else` branches (search for UX_FIXES).
 */
export const UX_FIXES = false;

export const DATA_DIR = path.join(__dirname, "..", ".data");
export const CLIP = path.join(DATA_DIR, "clip.webm");
export const SESSION_COOKIE = "sb_session";
