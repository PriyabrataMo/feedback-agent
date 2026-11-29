import { afterEach, describe, expect, test } from "bun:test";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import {
  type Values,
  addImport,
  detect,
  editApp,
  editLayout,
  editPage,
} from "../src/init";
import { SCOPES } from "../src/login";
import { ME } from "./fake-api";
import { kit } from "./kit";

const { fake, sb, config, line } = kit();

// --- a throwaway app on disk ---------------------------------------------------------------------

let dir = "";
afterEach(() => rmSync(dir, { recursive: true, force: true }));
const app = (files: Record<string, string>) => {
  dir = mkdtempSync(join(tmpdir(), "showbug-app-"));
  for (const [name, body] of Object.entries(files)) {
    mkdirSync(dirname(join(dir, name)), { recursive: true });
    writeFileSync(join(dir, name), body);
  }
  return dir;
};
const read = (name: string) => readFileSync(join(dir, name), "utf8");
const pkg = (extra: object = {}) => JSON.stringify({ name: "shop", dependencies: { next: "15.0.0", react: "19.0.0" }, ...extra });
const calls = () => fake.seen.map(line);
const posts = () => calls().filter((c) => c.startsWith("POST"));

const LAYOUT = `import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "Shop" };

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="font-sans">
        {children}
      </body>
    </html>
  );
}
`;
const V: Values = {
  loader: "https://app.example.test/sdk/loader.js",
  api: "https://api.example.test",
  key: "pk_test_key_1",
};
const NEXT_TAG = (pad: string) =>
  [
    "<Script",
    `  src="${V.loader}"`,
    "  data-key={process.env.NEXT_PUBLIC_SHOWBUG_KEY}",
    `  data-api="${V.api}"`,
    '  strategy="afterInteractive"',
    "/>",
  ]
    .map((l) => pad + l)
    .join("\n");
const WITH_SCRIPT = LAYOUT.replace(
  'import "./globals.css";\n',
  'import "./globals.css";\nimport Script from "next/script";\n',
).replace("        {children}\n", `        {children}\n${NEXT_TAG("        ")}\n`);

const PAGES_APP = `import type { AppProps } from "next/app";

export default function App({ Component, pageProps }: AppProps) {
  return <Component {...pageProps} />;
}
`;
const PAGE = `<!doctype html>
<html lang="en">
  <head><title>Landing</title></head>
  <body>
    <h1>Hello</h1>
  </body>
</html>
`;
const tag = (key: string) =>
  `    <script\n      src="${V.loader}"\n      data-key="${key}"\n      data-api="${V.api}"\n      async\n    ></script>\n`;

// --- what is here -----------------------------------------------------------------------------------

describe("detecting the framework", () => {
  test("Next.js with an app router, wherever the layout is", () => {
    for (const file of ["app/layout.tsx", "src/app/layout.jsx", "app/layout.js"]) {
      app({ "package.json": pkg(), [file]: LAYOUT });
      expect(detect(dir)).toMatchObject({ kind: "next-app", file, port: 3000, name: "shop" });
    }
  });

  test("Next.js with a pages router when there is no app layout", () => {
    app({ "package.json": pkg(), "pages/_app.tsx": PAGES_APP, "app/page.tsx": "" });
    expect(detect(dir)).toMatchObject({ kind: "next-pages", file: "pages/_app.tsx" });
  });

  test("a single-page app is its index.html (Vite on 5173, Create React App in public/ on 3000)", () => {
    app({
      "package.json": JSON.stringify({ dependencies: { react: "19" }, devDependencies: { vite: "6" } }),
      "index.html": PAGE,
    });
    expect(detect(dir)).toMatchObject({ kind: "react", file: "index.html", port: 5173 });
    app({
      "package.json": JSON.stringify({ dependencies: { react: "19", "react-scripts": "5" } }),
      "public/index.html": PAGE,
    });
    expect(detect(dir)).toMatchObject({ kind: "react", file: "public/index.html", port: 3000 });
  });

  test("a folder with only an index.html is plain HTML, named after the folder", () => {
    app({ "index.html": PAGE });
    expect(detect(dir)).toEqual({ kind: "html", file: "index.html", port: 3000, name: basename(dir) });
  });

  test("the dev server's port is read from its script, and a package scope is dropped from the name", () => {
    for (const [dev, port] of [
      ["next dev -p 4000", 4000],
      ["next dev --port=4100", 4100],
      ["PORT=4200 next dev", 4200],
      ["next dev", 3000],
    ] as const) {
      app({
        "package.json": pkg({ name: "@acme/web", scripts: { dev } }),
        "app/layout.tsx": LAYOUT,
      });
      expect(detect(dir)).toMatchObject({ port, name: "web" });
    }
  });

  test("anything else says where to edit by hand", () => {
    app({ "package.json": "{}" });
    expect(detect(dir)).toEqual({ hint: expect.stringContaining("index.html") });
    app({ "package.json": pkg() });
    expect(detect(dir)).toEqual({ hint: expect.stringContaining("app/layout.tsx") });
    app({ "package.json": "not json at all" });
    expect(detect(dir)).toHaveProperty("hint");
  });

  test("--framework names the kind, and its file must exist", () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT, "index.html": PAGE });
    expect(detect(dir, "html")).toMatchObject({ kind: "html", file: "index.html" });
    app({ "package.json": pkg() });
    expect(detect(dir, "next-pages")).toEqual({ hint: "pages/_app.tsx" });
  });
});

// --- editing source -------------------------------------------------------------------------------

describe("editing source files", () => {
  test("the layout gets the Script component before </body>, and its import after the last import", () => {
    expect(editLayout(LAYOUT, V)).toBe(WITH_SCRIPT);
  });

  test("an import of next/script that is there is not added twice", () => {
    const own = LAYOUT.replace('import "./globals.css";', 'import "./globals.css";\nimport Script from "next/script";');
    const out = editLayout(own, V)!;
    expect(out.match(/next\/script/g)).toHaveLength(1);
    expect(out).toContain("<Script");
  });

  test("imports that span lines, side-effect imports and a leading directive are handled", () => {
    const multi = `import {\n  a,\n  b,\n} from "x";\nimport "./y.css";\nexport default () => <body></body>;\n`;
    expect(addImport(multi, 'import Script from "next/script";')).toBe(
      `import {\n  a,\n  b,\n} from "x";\nimport "./y.css";\nimport Script from "next/script";\nexport default () => <body></body>;\n`,
    );
    expect(addImport('"use client";\nconst a = 1;\n', 'import S from "s";')).toBe(
      '"use client";\nimport S from "s";\n\nconst a = 1;\n'.replace("\n\nconst", "\nconst"),
    );
    expect(addImport("const a = 1;\n", 'import S from "s";')).toBe('import S from "s";\n\nconst a = 1;\n');
  });

  test("a layout with no </body> cannot be edited (and says so by returning nothing)", () => {
    expect(editLayout("export default ({ children }) => <html>{children}</html>;\n", V)).toBeUndefined();
  });

  test("windows line endings and tabs are kept", () => {
    const crlf = LAYOUT.replace(/\n/g, "\r\n");
    const out = editLayout(crlf, V)!;
    expect(out.replace(/\r\n/g, "")).not.toContain("\n");
    expect(out).toContain("<Script\r\n");
    const tabbed = "<html>\n\t<body>\n\t\t{children}\n\t</body>\n</html>\n";
    expect(editLayout(tabbed, V)).toContain("\t\t<Script\n\t\t\tsrc=");
  });

  test("pages/_app puts the page and the script side by side in a fragment", () => {
    const out = editApp(PAGES_APP, V)!;
    expect(out).toBe(`import type { AppProps } from "next/app";
import Script from "next/script";

export default function App({ Component, pageProps }: AppProps) {
  return <>
    <Component {...pageProps} />
${NEXT_TAG("    ")}
  </>;
}
`);
  });

  test("pages/_app keeps its providers around the fragment", () => {
    const wrapped = PAGES_APP.replace(
      "  return <Component {...pageProps} />;",
      "  return (\n    <Theme>\n      <Component {...pageProps} />\n    </Theme>\n  );",
    );
    const out = editApp(wrapped, V)!;
    expect(out).toContain("<Theme>\n      <>\n        <Component {...pageProps} />\n        <Script");
    expect(out).toContain("      </>\n    </Theme>");
    expect(editApp("export default function App() { return null; }\n", V)).toBeUndefined();
  });

  test("index.html gets the script tag before </body>, or before </html>", () => {
    expect(editPage(PAGE, V)).toBe(PAGE.replace("  </body>", `${tag(V.key)}  </body>`));
    const bare = "<html>\n<p>hi</p>\n</html>\n";
    expect(editPage(bare, V)).toContain('  <script\n    src="https://app.example.test/sdk/loader.js"');
    expect(editPage("<p>no document at all</p>", V)).toBeUndefined();
  });
});

// --- the command ----------------------------------------------------------------------------------

describe("init in a Next.js app", () => {
  test("creates the project, allows localhost, edits the layout, writes .env.local, and prints the diff", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(calls()).toEqual([
      "GET /orgs/org_1/projects",
      "GET /me",
      "POST /orgs/org_1/projects",
      "GET /orgs/org_1/projects/prj_2/keys",
    ]);
    const create = fake.seen[2];
    expect(create.body).toEqual({ name: "shop", allowedOrigins: ["http://localhost:3000"] });
    expect(create.headers["idempotency-key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(read("app/layout.tsx")).toBe(WITH_SCRIPT);
    expect(read(".env.local")).toBe("NEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2\n");
    // the person sees what changed, as a diff, and what to do next
    for (const text of [
      "Framework: Next.js (app router), app/layout.tsx",
      "shop, will be created",
      "will allow http://localhost:3000",
      "--- a/app/layout.tsx",
      '+import Script from "next/script";',
      "+++ b/.env.local",
      "+NEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2",
      "shop (prj_2), created",
      "showbug doctor --project prj_2 --url http://localhost:3000",
      "NEXT_PUBLIC_SHOWBUG_KEY where the app is hosted too",
    ])
      expect(r.out).toContain(text);
  });

  test("uses the project that has the app's name, and only adds the origin that is missing", async () => {
    app({ "package.json": pkg({ name: "demo" }), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(calls()).toEqual([
      "GET /orgs/org_1/projects",
      "GET /me",
      "GET /orgs/org_1/projects/prj_1/keys",
      "POST /orgs/org_1/projects/prj_1/origins",
      "GET /orgs/org_1/projects/prj_1/keys",
    ]);
    expect(fake.seen[3].body).toEqual({ origin: "http://localhost:3000" });
    expect(read(".env.local")).toBe("NEXT_PUBLIC_SHOWBUG_KEY=pk_demo_key_1\n");
    expect(r.out).toContain("Demo (prj_1), existing");
  });

  test("--project takes an id or a name; an unknown id is an error and a new name makes a project", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    expect((await sb(["init", "--yes", "--project", "prj_1"], { cwd: dir })).code).toBe(0);
    expect(posts()).toEqual(["POST /orgs/org_1/projects/prj_1/origins"]);
    fake.reset();
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const missing = await sb(["init", "--yes", "--project", "prj_nope"], { cwd: dir });
    expect([missing.code, missing.err]).toEqual([1, "error: no project with id prj_nope (not_found)\n"]);
    expect(posts()).toEqual([]);
    fake.reset();
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    await sb(["init", "--yes", "--project", "Brand new site"], { cwd: dir });
    expect(fake.seen.find((s) => s.method === "POST")!.body).toMatchObject({ name: "Brand new site" });
  });

  test("--origin adds production origins (as origins), and a bad one is a usage error before anything is sent", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    await sb(
      ["init", "--yes", "--origin", "https://shop.example.com/some/path", "--origin", "https://www.example.com", "--origin", "https://shop.example.com"],
      { cwd: dir },
    );
    expect(fake.seen.find((s) => s.method === "POST")!.body).toEqual({
      name: "shop",
      allowedOrigins: ["http://localhost:3000", "https://shop.example.com", "https://www.example.com"],
    });
    fake.reset();
    const bad = await sb(["init", "--yes", "--origin", "shop.example.com"], { cwd: dir });
    expect(bad.code).toBe(2);
    expect(fake.seen).toEqual([]);
  });

  test("a project with no active key gets one, and is installed with it", async () => {
    (fake.projects.get("prj_1")!.keys as { status: string }[])[0].status = "revoked";
    app({ "package.json": pkg({ name: "demo" }), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(0);
    const made = fake.seen.find((s) => s.method === "POST" && s.path.endsWith("/keys"))!;
    expect(made.body).toEqual({ label: "init" });
    expect(made.headers["idempotency-key"]).toBeDefined();
    expect(read(".env.local")).toBe("NEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_prj_1_2\n");
  });

  test("running it again changes nothing and says it is installed", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    await sb(["init", "--yes"], { cwd: dir });
    const layout = read("app/layout.tsx");
    fake.seen.length = 0;
    const again = await sb(["init", "--yes"], { cwd: dir });
    expect(again.code).toBe(0);
    expect(again.out).toContain("already installed in app/layout.tsx");
    expect(posts()).toEqual([]);
    expect(read("app/layout.tsx")).toBe(layout);
    expect(JSON.parse((await sb(["init", "--yes", "--json"], { cwd: dir })).out)).toMatchObject({
      ok: true,
      changed: false,
      alreadyInstalled: true,
    });
  });

  test(".env.local keeps its other lines, and none of them is printed", async () => {
    app({
      "package.json": pkg(),
      "app/layout.tsx": LAYOUT,
      ".env.local": "DATABASE_URL=postgres://user:hunter2@db/shop\nOTHER=1",
    });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(read(".env.local")).toBe(
      "DATABASE_URL=postgres://user:hunter2@db/shop\nOTHER=1\nNEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2\n",
    );
    expect(r.out + r.err).not.toContain("hunter2");
    expect(r.out).toContain("+NEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2");
  });

  test("a different key already in .env.local is left alone, unless --yes replaces it", async () => {
    const files = {
      "package.json": pkg(),
      "app/layout.tsx": LAYOUT,
      ".env.local": "SECRET=s3cret\nNEXT_PUBLIC_SHOWBUG_KEY=pk_somebody_else\n",
    };
    app(files);
    // on a terminal, confirmed: the layout is edited, the other key is not touched, and the person is told
    const kept = await sb(["init"], { cwd: dir, tty: true, answers: ["", "", "y"] });
    expect(kept.code).toBe(0);
    expect(read(".env.local")).toBe(files[".env.local"]);
    expect(kept.out).toContain("already set to a different key: left as it is (pass --yes to replace it)");
    expect(read("app/layout.tsx")).toContain("<Script");
    fake.reset();
    app(files);
    const replaced = await sb(["init", "--yes"], { cwd: dir });
    expect(read(".env.local")).toBe("SECRET=s3cret\nNEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2\n");
    expect(replaced.out).toContain("-NEXT_PUBLIC_SHOWBUG_KEY=pk_somebody_else");
    expect(replaced.out + replaced.err).not.toContain("s3cret");
  });

  test("a pages-router app is edited in pages/_app", async () => {
    app({ "package.json": pkg(), "pages/_app.tsx": PAGES_APP });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(read("pages/_app.tsx")).toContain("<Script");
    expect(read(".env.local")).toBe("NEXT_PUBLIC_SHOWBUG_KEY=pk_new_key_2\n");
  });
});

describe("init in a page or a single-page app", () => {
  test("plain HTML gets the key in the tag, and no .env.local", async () => {
    app({ "index.html": PAGE });
    const r = await sb(["init", "--yes", "--project", "Landing"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(read("index.html")).toBe(PAGE.replace("  </body>", `${tag("pk_new_key_2")}  </body>`));
    expect(existsSync(join(dir, ".env.local"))).toBe(false);
    expect(fake.seen.find((s) => s.method === "POST")!.body).toEqual({
      name: "Landing",
      allowedOrigins: ["http://localhost:3000"],
    });
  });

  test("a Vite app is allowed on its own port", async () => {
    app({
      "package.json": JSON.stringify({ name: "spa", dependencies: { react: "19" }, devDependencies: { vite: "6" } }),
      "index.html": PAGE,
    });
    await sb(["init", "--yes"], { cwd: dir });
    expect(fake.seen.find((s) => s.method === "POST")!.body).toMatchObject({
      allowedOrigins: ["http://localhost:5173"],
    });
    expect(read("index.html")).toContain("data-key=");
  });

  test("--framework chooses the file when there are several, and a bad name is a usage error", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT, "index.html": PAGE });
    await sb(["init", "--yes", "--framework", "html"], { cwd: dir });
    expect(read("app/layout.tsx")).toBe(LAYOUT);
    expect(read("index.html")).toContain("<script");
    fake.reset();
    const bad = await sb(["init", "--yes", "--framework", "vue"], { cwd: dir });
    expect([bad.code, fake.seen.length]).toEqual([2, 0]);
  });

  test("--dir names the app's folder", async () => {
    app({ "index.html": PAGE });
    const r = await sb(["init", "--yes", "--project", "Landing", "--dir", dir]);
    expect(r.code).toBe(0);
    expect(read("index.html")).toContain("<script");
    const nope = await sb(["init", "--yes", "--dir", join(dir, "nothing-here")]);
    expect(nope.code).toBe(2);
  });
});

describe("what init does before it changes anything", () => {
  test("--dry-run reads, prints the plan with a stand-in key, and changes nothing", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--dry-run"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(calls()).toEqual(["GET /orgs/org_1/projects", "GET /me"]);
    expect(read("app/layout.tsx")).toBe(LAYOUT);
    expect(existsSync(join(dir, ".env.local"))).toBe(false);
    expect(r.out).toContain("+NEXT_PUBLIC_SHOWBUG_KEY=pk_your_project_key");
    expect(r.out).toContain("The key is created when you apply");
    expect(r.out).toContain("Dry run: nothing was changed.");
  });

  test("--dry-run does not sign in, even when there is no token", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--dry-run"], { cwd: dir, env: { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" } });
    expect(r.code).toBe(3);
    expect(r.err).toContain("(config)");
    expect(fake.seen).toEqual([]);
    expect(existsSync(config())).toBe(false);
  });

  test("with no terminal and no --yes it prints the plan, changes nothing and exits 2", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init"], { cwd: dir });
    expect(r.code).toBe(2);
    expect(r.err).toContain("nothing was changed: run again with --yes");
    expect(r.out).toContain("+import Script");
    expect(posts()).toEqual([]);
    expect(read("app/layout.tsx")).toBe(LAYOUT);
  });

  test("on a terminal it asks for the project and a production origin, shows the plan, and asks once more", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init"], { cwd: dir, tty: true, answers: ["", "https://shop.example.com", "y"] });
    expect(r.code).toBe(0);
    expect(r.asked.map((a) => a.prompt)).toEqual([
      "Project name or id [shop]: ",
      "Production origin, e.g. https://app.example.com (Enter to skip): ",
      "\nApply these changes? [y/N] ",
    ]);
    expect(r.err).toContain("Projects: Demo (prj_1)");
    expect(fake.seen.find((s) => s.method === "POST")!.body).toEqual({
      name: "shop",
      allowedOrigins: ["http://localhost:3000", "https://shop.example.com"],
    });
    expect(read("app/layout.tsx")).toBe(WITH_SCRIPT);
  });

  test("on a terminal, anything but a yes changes nothing", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init"], { cwd: dir, tty: true, answers: ["", "", "n"] });
    expect(r.code).toBe(1);
    expect(r.err).toContain("(aborted)");
    expect(posts()).toEqual([]);
    expect(read("app/layout.tsx")).toBe(LAYOUT);
  });

  test("an answer at the project prompt picks that project", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    await sb(["init"], { cwd: dir, tty: true, answers: ["prj_1", "", "y"] });
    expect(posts()).toEqual(["POST /orgs/org_1/projects/prj_1/origins"]);
  });
});

describe("when init cannot go on", () => {
  test("an unknown framework exits 2 naming where to edit by hand, and touches nothing", async () => {
    app({ "package.json": "{}" });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(2);
    expect(r.err).toContain("by hand");
    expect(r.err).toContain("index.html");
    expect(r.err).toContain("showbug snippet <project>");
    expect(fake.seen).toEqual([]);
  });

  test("...and prints the snippet when a project was named", async () => {
    app({ "package.json": "{}" });
    const r = await sb(["init", "--yes", "--project", "prj_1"], { cwd: dir });
    expect(r.code).toBe(2);
    expect(r.out).toContain('data-key="pk_demo_key_1"');
    expect(r.err).toContain("printed above");
    const j = await sb(["init", "--yes", "--project", "prj_1", "--json"], { cwd: dir });
    expect(j.out).toBe("");
    expect(JSON.parse(j.err).error).toMatchObject({
      code: "unknown_framework",
      status: null,
      file: expect.stringContaining("index.html"),
      snippet: expect.stringContaining("pk_demo_key_1"),
    });
    expect(posts()).toEqual([]);
  });

  test("a layout with nowhere to put the script is an exit 2 before the project is made", async () => {
    app({
      "package.json": pkg(),
      "app/layout.tsx": "export default ({ children }: any) => <html>{children}</html>;\n",
    });
    const r = await sb(["init", "--yes", "--json"], { cwd: dir });
    expect(r.code).toBe(2);
    expect(JSON.parse(r.err).error).toMatchObject({ code: "cannot_edit", file: "app/layout.tsx" });
    expect(posts()).toEqual([]);
  });

  test("install values that could not go safely into source code stop it before anything is written", async () => {
    fake.me = { ...ME, loaderUrl: 'https://x.test/"><script>alert(1)</script>' };
    app({ "package.json": pkg({ name: "demo" }), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes"], { cwd: dir });
    expect(r.code).toBe(1);
    expect(r.err).toContain("(bad_response)");
    expect(read("app/layout.tsx")).toBe(LAYOUT);
    fake.reset();
    fake.me = { ...ME, loaderUrl: "javascript:alert(1)" };
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    expect((await sb(["init", "--yes"], { cwd: dir })).code).toBe(1);
    expect(posts()).toEqual([]);
  });

  test.skipIf(process.getuid?.() === 0)(
    "a file that cannot be written after the project exists says which project and what to do",
    async () => {
      app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
      chmodSync(join(dir, "app/layout.tsx"), 0o444);
      const r = await sb(["init", "--yes"], { cwd: dir });
      expect(r.code).toBe(1);
      expect(r.err).toContain("(write_failed)");
      expect(r.err).toContain("prj_2");
      expect(r.err).toContain("showbug snippet prj_2");
    },
  );
});

describe("init when you are not signed in", () => {
  test("it signs in with the browser first (asking for developer scopes), then carries on", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes"], { cwd: dir, env: { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" } });
    expect(r.code).toBe(0);
    expect(calls().slice(0, 2)).toEqual(["POST /device/code", "POST /device/token"]);
    expect((fake.device.requests[0] as { scopes: string[] }).scopes).toEqual(
      SCOPES.filter((s) => /^(projects|keys|integrations):/.test(s) || s === "sessions:read"),
    );
    expect(r.err).toContain("ABCD-EFGH");
    expect(r.opened).toHaveLength(1);
    expect(JSON.parse(readFileSync(config(), "utf8")).token).toBeDefined();
    expect(read("app/layout.tsx")).toBe(WITH_SCRIPT);
    expect(posts()).toContain("POST /orgs/org_1/projects");
  });

  test("with --json the plan and the sign-in text stay on stderr and stdout is one JSON result", async () => {
    app({ "package.json": pkg(), "app/layout.tsx": LAYOUT });
    const r = await sb(["init", "--yes", "--json"], { cwd: dir });
    expect(r.code).toBe(0);
    expect(r.out.trim().split("\n")).toHaveLength(1);
    const out = JSON.parse(r.out);
    expect(out).toMatchObject({
      ok: true,
      dryRun: false,
      changed: true,
      framework: "next-app",
      file: "app/layout.tsx",
      project: { id: "prj_2", name: "shop", status: "created" },
      origins: { added: ["http://localhost:3000"] },
    });
    expect(out.files.map((f: { path: string }) => f.path)).toEqual(["app/layout.tsx", ".env.local"]);
    expect(out.files[0].diff).toContain("+import Script");
    expect(r.err).toContain("--- a/app/layout.tsx");
  });
});

describe("snippet", () => {
  test("prints the script tag with the project's live key; a name works as well as an id", async () => {
    for (const word of ["prj_1", "Demo", "demo"]) {
      const r = await sb(["snippet", word]);
      expect(r.code).toBe(0);
      expect(r.out).toBe(
        `<script\n  src="${ME.loaderUrl}"\n  data-key="pk_demo_key_1"\n  data-api="${ME.apiUrl}"\n  async\n></script>\n`,
      );
    }
  });

  test("next-app: the Script component and the .env.local line; --json has the parts", async () => {
    const r = await sb(["snippet", "prj_1", "--framework", "next-app"]);
    expect(r.out).toContain('import Script from "next/script";');
    expect(r.out).toContain("data-key={process.env.NEXT_PUBLIC_SHOWBUG_KEY}");
    expect(r.out).toContain("NEXT_PUBLIC_SHOWBUG_KEY=pk_demo_key_1");
    const j = JSON.parse((await sb(["snippet", "prj_1", "--json"])).out);
    expect(j).toMatchObject({ project: "prj_1", publicKey: "pk_demo_key_1", loaderUrl: ME.loaderUrl, apiUrl: ME.apiUrl });
  });

  test("an unknown project, a project with no live key, and a bad --framework are clear errors", async () => {
    expect((await sb(["snippet", "nope"])).err).toContain("(not_found)");
    (fake.projects.get("prj_1")!.keys as { status: string }[])[0].status = "revoked";
    const none = await sb(["snippet", "prj_1"]);
    expect([none.code, none.err]).toEqual([1, "error: the project has no active key (no_active_key)\n"]);
    expect((await sb(["snippet", "prj_1", "--framework", "vue"])).code).toBe(2);
  });
});
