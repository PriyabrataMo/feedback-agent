import { randomBytes } from "node:crypto";
import path from "node:path";

const port = (name: string, fallback: number) =>
  Number(process.env[name] ?? fallback);

export const WEB_PORT = port("E2E_WEB_PORT", 3115);
export const API_PORT = port("E2E_API_PORT", 8115);
export const MONGO_PORT = port("E2E_MONGO_PORT", 27115);
/** The fake Linear and GitHub the API is pointed at (scripts/providers.ts), so tickets can be made without either. */
export const LINEAR_PORT = port("E2E_LINEAR_PORT", 8116);
export const GITHUB_PORT = port("E2E_GITHUB_PORT", 8117);

/** The OAuth client the API is given for Linear, to be checked against what the fake Linear was sent. Made up, and only the fake sees it. */
export const LINEAR_CLIENT_ID = "e2e-linear-client";
export const LINEAR_CLIENT_SECRET = "e2e-linear-client-secret";

/** The GitHub App the API is given (made up: the fake GitHub accepts any App whose token is signed by a key it was given). */
export const GITHUB_APP = {
  id: "424242",
  slug: "showbug-e2e",
  clientId: "e2e-github-app-client",
  clientSecret: "e2e-github-app-client-secret",
  webhookSecret: "e2e-github-app-webhook-secret",
};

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

export const DATA_DIR = path.join(__dirname, "..", ".data");
export const CLIP = path.join(DATA_DIR, "clip.webm");
export const SESSION_COOKIE = "sb_session";

/**
 * The public demo of the suite's own stack: scripts/api.sh makes its org, project and key (app.cli demo-setup)
 * before the API starts, and the web app embeds this key on /demo.
 */
export const PUBLIC_DEMO = {
  owner: "e2e-public-demo@showbug.test",
  key: "pk_e2e_public_demo",
};
