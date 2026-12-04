import crypto from "node:crypto";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";
import {
  API_PORT,
  API_URL,
  BASE_URL,
  DATA_DIR,
  DB_NAME,
  DEMO,
  GITHUB_APP,
  GITHUB_PORT,
  LINEAR_CLIENT_ID,
  LINEAR_CLIENT_SECRET,
  LINEAR_PORT,
  LOCAL,
  MONGODB_URI,
  MONGO_PORT,
  OWN_STACK,
  PUBLIC_DEMO,
  WEB_PORT,
} from "./support/env";
import { scryptHash } from "./support/password";

const CI = !!process.env.CI;
// Computed once, by the runner: its workers inherit the environment.
if (OWN_STACK) process.env.E2E_DEMO_HASH ||= scryptHash(DEMO.password);

// python-dotenv fills in only what the environment leaves unset, so these are set (empty) to keep the
// developer's apps/api/.env (a live OpenAI key, a real storage bucket) out of a test run.
const blank = Object.fromEntries(
  [
    "OPENAI_API_KEY",
    "LINEAR_API_KEY",
    "LINEAR_TEAM_ID",
    "TICKET_WEBHOOK_URL",
    "TICKET_WEBHOOK_SECRET",
    "GOOGLE_CLIENT_ID",
    "S3_BUCKET",
    "S3_REGION",
    "S3_ENDPOINT_URL",
    "S3_KEY_PREFIX",
  ].map((name) => [name, ""]),
);

const api = {
  ...blank,
  APP_ENV: "development",
  // The specs seed states the worker's lifecycle jobs would change (a session that never ended is abandoned,
  // an old one expires), so the in-process worker does not schedule them here (apps/api/tests/test_lifecycle.py covers them).
  LIFECYCLE: "off",
  MONGODB_URI: MONGODB_URI ?? "",
  MONGODB_DB: DB_NAME,
  WAITLIST_DB: `${DB_NAME}_waitlist`,
  STORAGE_BACKEND: "local",
  DATA_DIR: path.join(DATA_DIR, "api"),
  // A Fernet key: 32 random bytes, URL-safe base64 with its padding.
  SECRETS_KEY: `${crypto.randomBytes(32).toString("base64url")}=`,
  DEMO_LOGIN_EMAIL: DEMO.email,
  DEMO_LOGIN_PASSWORD_HASH: process.env.E2E_DEMO_HASH ?? "",
  DASHBOARD_BASE_URL: BASE_URL,
  WAITLIST_ALLOWED_ORIGINS: BASE_URL,
  EMAIL_PROVIDER: "log",
  // Linear and GitHub are the fakes of scripts/providers.ts (the API ignores this in production).
  PROVIDER_URLS: JSON.stringify({
    "api.linear.app": `http://127.0.0.1:${LINEAR_PORT}`,
    "api.github.com": `http://127.0.0.1:${GITHUB_PORT}`,
    "github.com": `http://127.0.0.1:${GITHUB_PORT}`, // the App's user-token exchange
    "hooks.slack.com": `http://127.0.0.1:${LINEAR_PORT}`,
  }),
  // Linear's OAuth app, so "Connect Linear" is offered; its token endpoint is the fake's (PROVIDER_URLS above).
  LINEAR_OAUTH_CLIENT_ID: LINEAR_CLIENT_ID,
  LINEAR_OAUTH_CLIENT_SECRET: LINEAR_CLIENT_SECRET,
  // A GitHub App of the suite's own, with a key made for this run: "Install GitHub App" is offered, and the App's
  // webhook is checked against this secret.
  GITHUB_APP_ID: GITHUB_APP.id,
  GITHUB_APP_SLUG: GITHUB_APP.slug,
  GITHUB_APP_PRIVATE_KEY: crypto
    .generateKeyPairSync("rsa", { modulusLength: 2048 })
    .privateKey.export({ type: "pkcs8", format: "pem" })
    .toString(),
  GITHUB_APP_CLIENT_ID: GITHUB_APP.clientId,
  GITHUB_APP_CLIENT_SECRET: GITHUB_APP.clientSecret,
  GITHUB_APP_WEBHOOK_SECRET: GITHUB_APP.webhookSecret,
  // The public demo's org, project and fixed key (scripts/api.sh, docs/public-demo.md).
  E2E_PUBLIC_DEMO_OWNER: PUBLIC_DEMO.owner,
  E2E_PUBLIC_DEMO_ORIGIN: BASE_URL,
  E2E_PUBLIC_DEMO_KEY: PUBLIC_DEMO.key,
  E2E_API_PORT: String(API_PORT),
  E2E_MONGO_PORT: String(MONGO_PORT),
  E2E_MONGODB_DB: DB_NAME,
};

const web = {
  PUBLIC_API_URL: API_URL,
  SHOWBUG_API_URL: API_URL,
  SITE_URL: BASE_URL,
  APP_URL: BASE_URL,
  GOOGLE_CLIENT_ID: "",
  GOOGLE_CLIENT_SECRET: "",
  DEMO_PUBLIC_KEY: PUBLIC_DEMO.key,
  // The landing page's waitlist route writes to MongoDB itself, into the database the API's waitlist uses.
  MONGODB_URI: MONGODB_URI ?? "",
  MONGODB_DB: `${DB_NAME}_waitlist`,
  // A production build refuses to hash a visitor's address without one. Not a secret: it salts throwaway data.
  WAITLIST_IP_SALT: "e2e-waitlist-salt",
};

export default defineConfig({
  testDir: "tests",
  globalSetup: "./support/global-setup.ts",
  outputDir: "test-results",
  fullyParallel: true,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  workers: CI ? 2 : undefined,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: CI
    ? [["github"], ["list"], ["html", { open: "never" }]]
    : [["list"], ["html", { open: "never" }]],
  // Against a deployed environment only what needs no private database, receiver or fresh account runs.
  grepInvert: LOCAL ? undefined : /@local/,
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // The session pages play recordings: a run makes no sound.
        launchOptions: { args: ["--mute-audio"] },
      },
    },
  ],
  webServer: OWN_STACK
    ? [
        {
          name: "api",
          command: "bash scripts/api.sh",
          cwd: __dirname,
          url: `${API_URL}/readyz`,
          timeout: 120_000,
          reuseExistingServer: !CI,
          stderr: "pipe",
          env: api,
        },
        {
          name: "providers",
          command: "bun scripts/providers.ts",
          cwd: __dirname,
          url: `http://127.0.0.1:${LINEAR_PORT}/health`,
          timeout: 30_000,
          reuseExistingServer: !CI,
          stderr: "pipe",
        },
        {
          name: "web",
          // A copy of the tree may be built instead (E2E_WEB_DIR) where Next already runs in apps/web.
          command: `bun run build && bun run start -p ${WEB_PORT} -H 127.0.0.1`,
          cwd:
            process.env.E2E_WEB_DIR ??
            path.join(__dirname, "..", "apps", "web"),
          url: `${BASE_URL}/login`,
          timeout: 300_000,
          reuseExistingServer: !CI,
          stdout: CI ? "pipe" : "ignore",
          stderr: "pipe",
          env: web,
        },
      ]
    : undefined,
});
