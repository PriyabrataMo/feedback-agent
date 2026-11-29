import { randomUUID } from "node:crypto";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { CliError, usage } from "./client";
import { needToken } from "./config";
import { unifiedDiff } from "./diff";
import { type Me, deviceLogin, parseScopes } from "./login";
import { type Row, isRow } from "./output";
import { type Ctx, str, strs } from "./types";

export type Kind = "next-app" | "next-pages" | "react" | "html";
const KINDS: Kind[] = ["next-app", "next-pages", "react", "html"];
const LABEL: Record<Kind, string> = {
  "next-app": "Next.js (app router)",
  "next-pages": "Next.js (pages router)",
  react: "a single-page app (index.html)",
  html: "plain HTML (index.html)",
};
const ENV_KEY = "NEXT_PUBLIC_SHOWBUG_KEY";
const PLACEHOLDER = "pk_your_project_key"; // what a plan shows while the project's key does not exist yet

// --- what is here ---------------------------------------------------------------------------------

type Pkg = {
  name?: string;
  dependencies?: Record<string, string>;
  devDependencies?: Record<string, string>;
  scripts?: Record<string, string>;
};

function readPackage(dir: string): Pkg {
  try {
    const raw: unknown = JSON.parse(readFileSync(join(dir, "package.json"), "utf8"));
    return isRow(raw) ? (raw as Pkg) : {};
  } catch {
    return {};
  }
}

export type Found = { kind: Kind; file: string; port: number; name: string };

const EXT = ["tsx", "jsx", "ts", "js"];
const first = (dir: string, names: string[]) =>
  names.find((n) => existsSync(join(dir, n)));

/** The framework, the file the script goes in, the dev server's port and a name for the project; or where to edit by hand. */
export function detect(dir: string, forced?: Kind): Found | { hint: string } {
  const pkg = readPackage(dir);
  const deps = { ...pkg.dependencies, ...pkg.devDependencies };
  const layout = first(
    dir,
    ["app", "src/app"].flatMap((d) => EXT.map((e) => `${d}/layout.${e}`)),
  );
  const pagesApp = first(
    dir,
    ["pages", "src/pages"].flatMap((d) => EXT.map((e) => `${d}/_app.${e}`)),
  );
  const page = first(dir, ["index.html", "public/index.html"]);
  const spa = Boolean(deps.react || deps.vite || deps["react-scripts"]);
  const kind =
    forced ??
    (deps.next
      ? layout
        ? "next-app"
        : pagesApp
          ? "next-pages"
          : undefined
      : page
        ? spa
          ? "react"
          : "html"
        : undefined);
  const file =
    kind === "next-app" ? layout : kind === "next-pages" ? pagesApp : page;
  if (!kind || !file)
    return {
      hint:
        kind === "next-app" || (!kind && deps.next)
          ? "app/layout.tsx (app router) or pages/_app.tsx (pages router)"
          : kind === "next-pages"
            ? "pages/_app.tsx"
            : "the page template your site serves (index.html, before </body>)",
    };
  const run = `${pkg.scripts?.dev ?? ""} ${pkg.scripts?.start ?? ""}`;
  const port =
    /(?:--port|-p)[ =](\d{2,5})\b/.exec(run) ?? /\bPORT=(\d{2,5})\b/.exec(run);
  return {
    kind,
    file,
    port: port ? Number(port[1]) : deps.vite ? 5173 : 3000,
    name: (pkg.name ?? "").replace(/^@[^/]+\//, "").trim() || basename(dir),
  };
}

// --- env files ------------------------------------------------------------------------------------

const quoted = (value: string) =>
  /^[A-Za-z0-9_.:/+=@%-]*$/.test(value) ? value : JSON.stringify(value);

/** `text` with NAME set to value: that line replaced, or one added; every other line is kept as it is. */
export function withEnvVar(text: string, name: string, value: string) {
  const eol = text.includes("\r\n") ? "\r\n" : "\n";
  const line = `${name}=${quoted(value)}`;
  const same = new RegExp(`^(?:export[ \\t]+)?${name}[ \\t]*=.*$`, "m");
  if (same.test(text)) return text.replace(same, () => line);
  return `${text === "" || text.endsWith("\n") ? text : text + eol}${line}${eol}`;
}

/** What NAME is set to in an env file, unquoted; undefined when it is not set. */
export function envVar(text: string, name: string) {
  const m = new RegExp(`^(?:export[ \\t]+)?${name}[ \\t]*=(.*)$`, "m").exec(text);
  if (!m) return undefined;
  const raw = m[1].trim();
  return /^(["']).*\1$/.test(raw) ? raw.slice(1, -1) : raw;
}

// --- editing source ---------------------------------------------------------------------------------

export type Values = { loader: string; api: string; key: string };

/** Only a web address and a public key may go into source code, whatever the API sent. */
function safe(v: Values): Values {
  const url = (u: string) => {
    try {
      return /^https?:$/.test(new URL(u).protocol) && !/["'`<>{}\s\\]/.test(u);
    } catch {
      return false;
    }
  };
  if (!url(v.loader) || !url(v.api) || !/^pk_[A-Za-z0-9_-]{6,64}$/.test(v.key))
    throw new CliError(
      "bad_response",
      "the API sent install values that cannot go into source code",
      1,
    );
  return v;
}

const htmlTag = (v: Values) => [
  "<script",
  `  src="${v.loader}"`,
  `  data-key="${v.key}"`,
  `  data-api="${v.api}"`,
  "  async",
  "></script>",
];
const nextTag = (v: Values) => [
  "<Script",
  `  src="${v.loader}"`,
  `  data-key={process.env.${ENV_KEY}}`,
  `  data-api="${v.api}"`,
  '  strategy="afterInteractive"',
  "/>",
];

const eolOf = (text: string) => (text.includes("\r\n") ? "\r\n" : "\n");
const unitOf = (lead: string) => (lead.includes("\t") ? "\t" : "  ");

/** The tag's lines under `base`; a tag is written with two spaces a level, and follows tabs where the file uses them. */
const indented = (lines: string[], base: string, unit: string) =>
  lines.map(
    (l) => base + l.replace(/^(?:  )+/, (m) => unit.repeat(m.length / 2)),
  );

/** `lines` on their own lines just before the last `closing` tag, one level deeper than it. Undefined: no such tag. */
function insertBefore(text: string, closing: string, lines: string[]) {
  const at = text.toLowerCase().lastIndexOf(closing);
  if (at < 0) return undefined;
  const eol = eolOf(text);
  const start = text.lastIndexOf("\n", at - 1) + 1;
  const lead = text.slice(start, at);
  const alone = /^[ \t]*$/.test(lead);
  const unit = unitOf(lead);
  const block =
    indented(lines, (alone ? lead : "") + unit, unit).join(eol) + eol;
  return alone
    ? text.slice(0, start) + block + text.slice(start)
    : text.slice(0, at) + eol + block + text.slice(at);
}

const IMPORT = /^import\b\s*(?:[^;'"]*?\bfrom\s*)?(["'])[^"']+\1;?[ \t]*$/gm;

/** `line` after the last import, or at the top (after a "use client" line). */
export function addImport(text: string, line: string) {
  const eol = eolOf(text);
  let end = -1;
  for (const m of text.matchAll(IMPORT)) end = m.index + m[0].length;
  if (end >= 0) return text.slice(0, end) + eol + line + text.slice(end);
  const directive = /^["']use (?:client|server)["'];?[ \t]*\r?\n/.exec(text);
  const at = directive ? directive[0].length : 0;
  return text.slice(0, at) + line + eol + (at ? "" : eol) + text.slice(at);
}

const usesScript = (text: string) => /from\s+["']next\/script["']/.test(text);
const IMPORT_SCRIPT = 'import Script from "next/script";';

/** app/layout.tsx: the Script component before </body>. Undefined when the layout has no </body> to put it in. */
export function editLayout(text: string, v: Values) {
  const out = insertBefore(text, "</body>", nextTag(v));
  return out === undefined || usesScript(out) ? out : addImport(out, IMPORT_SCRIPT);
}

/** pages/_app.tsx: the page component and the script side by side, in a fragment. */
export function editApp(text: string, v: Values) {
  const m = /^([ \t]*)(.*?)<Component\s+\{\.\.\.pageProps\}\s*\/>/m.exec(text);
  if (!m) return undefined;
  const [whole, indent, before] = m;
  const unit = unitOf(indent);
  const inner = indent + unit;
  const out =
    text.slice(0, m.index) +
    [
      `${indent}${before}<>`,
      `${inner}<Component {...pageProps} />`,
      ...indented(nextTag(v), inner, unit),
      `${indent}</>`,
    ].join(eolOf(text)) +
    text.slice(m.index + whole.length);
  return usesScript(out) ? out : addImport(out, IMPORT_SCRIPT);
}

/** index.html: the script tag before </body> (or </html>). */
export function editPage(text: string, v: Values) {
  return (
    insertBefore(text, "</body>", htmlTag(v)) ??
    insertBefore(text, "</html>", htmlTag(v))
  );
}

/** Already there, however it was put there: the loader's address, or the key read from the environment. */
const installed = (text: string, loader: string) =>
  text.includes(loader) ||
  /\/sdk\/loader\.js/.test(text) ||
  text.includes(ENV_KEY);

// --- the plan -------------------------------------------------------------------------------------

type Change = {
  path: string;
  before?: string;
  after: string;
};

/** The files this would change, given the key. `replace` lets an .env value that differs be overwritten. */
function planFiles(
  dir: string,
  found: Found,
  v: Values,
  replace: boolean,
): { changes: Change[]; notes: string[]; already: boolean } {
  const target = join(dir, found.file);
  const text = readFileSync(target, "utf8");
  const next = found.kind.startsWith("next");
  const edit =
    found.kind === "next-app"
      ? editLayout
      : found.kind === "next-pages"
        ? editApp
        : editPage;
  const changes: Change[] = [];
  const notes: string[] = [];
  const already = installed(text, v.loader);
  let after = text;
  if (!already) {
    const edited = edit(text, v);
    if (edited === undefined)
      throw new CliError(
        "cannot_edit",
        `could not find where to put the script in ${found.file}: add the snippet there by hand (showbug snippet <project>)`,
        2,
        null,
        { file: found.file },
      );
    after = edited;
    changes.push({ path: found.file, before: text, after });
  }
  if (next && after.includes(ENV_KEY)) {
    const envPath = join(dir, ".env.local");
    const env = existsSync(envPath) ? readFileSync(envPath, "utf8") : undefined;
    const current = env === undefined ? undefined : envVar(env, ENV_KEY);
    if (current && current !== v.key && !replace)
      notes.push(
        `${ENV_KEY} in .env.local is already set to a different key: left as it is (pass --yes to replace it)`,
      );
    else if (current !== v.key)
      changes.push({
        path: ".env.local",
        before: env,
        after: withEnvVar(env ?? "", ENV_KEY, v.key),
      });
    notes.push(`Set ${ENV_KEY} where the app is hosted too (it is a public key, not a secret).`);
  }
  return { changes, notes, already };
}

const diffOf = (ch: Change) =>
  unifiedDiff(ch.path, ch.before, ch.after, ch.path === ".env.local" ? 0 : 3);

// --- the command ----------------------------------------------------------------------------------

type Project = {
  id: string;
  name: string;
  slug?: string;
  allowedOrigins?: string[];
};

const origin = (value: string) => {
  try {
    const u = new URL(value);
    if (/^https?:$/.test(u.protocol)) return u.origin;
  } catch {
    // fall through
  }
  throw usage(`--origin must look like https://app.example.com, not '${value}'`);
};

type Key = { id: string; publicKey: string; status: string };

const seen = new WeakMap<Ctx, Promise<Me>>();
/** /me, asked once per command. */
const meOf = (c: Ctx) => {
  let me = seen.get(c);
  if (!me) seen.set(c, (me = c.client("GET", "/me") as Promise<Me>));
  return me;
};

/** Where the script loads from and which API it talks to (the API says so in /me), and the project's live key. */
export async function installOf(c: Ctx, project: string): Promise<Values & { keyId: string }> {
  const me = await meOf(c);
  if (!me.loaderUrl || !me.apiUrl)
    throw new CliError(
      "bad_response",
      "the API did not say where the Showbug script is loaded from: update the API",
      1,
    );
  const { keys = [] } = (await c.client(
    "GET",
    `/orgs/${await c.org()}/projects/${project}/keys`,
  )) as { keys?: Key[] };
  const key = keys.find((k) => k.status === "active");
  if (!key)
    throw new CliError("no_active_key", "the project has no active key", 1, null, {
      fix: `showbug keys create ${project}`,
    });
  return {
    ...safe({ loader: me.loaderUrl, api: me.apiUrl, key: key.publicKey }),
    keyId: key.id,
  };
}

/** The project a word names: its id, its name (any case) or its slug. */
export const named = (projects: Project[], word: string) =>
  projects.find((p) => p.id === word) ??
  projects.find((p) => p.name.toLowerCase() === word.toLowerCase() || p.slug === word);

async function unknownFramework(c: Ctx, dir: string, hint: string): Promise<never> {
  let snippet: string | undefined;
  const want = str(c.v.project);
  if (want && c.s.token) {
    // A project was named: reading it is harmless, and the snippet is what the person needs.
    try {
      const org = await c.org();
      const { projects = [] } = (await c.client("GET", `/orgs/${org}/projects`)) as {
        projects?: Project[];
      };
      const project = named(projects, want);
      if (project) snippet = htmlTag(await installOf(c, project.id)).join("\n");
    } catch {
      // the hint below still says how
    }
  }
  if (snippet && !c.json) c.io.out(`${snippet}\n`);
  throw new CliError(
    "unknown_framework",
    `could not tell where to put the Showbug script in ${dir}: add the snippet to ${hint} by hand${snippet ? " (printed above)" : "; print it with `showbug snippet <project>`"}`,
    2,
    null,
    { file: hint, ...(snippet && { snippet }) },
  );
}

/** `init`: install Showbug in the app in this directory. */
export async function init(c: Ctx): Promise<Row> {
  const { io, v } = c;
  const dir = resolve(io.cwd, str(v.dir) ?? ".");
  if (!existsSync(dir) || !statSync(dir).isDirectory())
    throw usage(`${dir} is not a directory`);
  const dry = v["dry-run"] === true;
  const yes = v.yes === true;
  const ask = io.tty && !yes;
  const forced = str(v.framework);
  if (forced !== undefined && !KINDS.includes(forced as Kind))
    throw usage(`--framework must be one of ${KINDS.join(", ")}`);

  const given = (strs(v.origin) ?? []).map(origin);
  const found = detect(dir, forced as Kind | undefined);
  if ("hint" in found) return unknownFramework(c, dir, found.hint);
  const say = (text: string) => (c.json ? io.err : io.out)(`${text}\n`);

  if (!c.s.token) {
    if (dry) needToken(undefined); // a dry run writes nothing, not even a login
    await deviceLogin(c, {
      scopes: parseScopes("developer"),
      browser: v["no-browser"] !== true,
    });
  }
  const org = await c.org();
  const O = `/orgs/${org}`;
  const { projects = [] } = (await c.client("GET", `${O}/projects`)) as {
    projects?: Project[];
  };

  // which project
  let word = str(v.project);
  if (!word && ask) {
    if (projects.length)
      io.err(`Projects: ${projects.map((p) => `${p.name} (${p.id})`).join(", ")}\n`);
    word =
      (await io.ask(`Project name or id [${found.name}]: `)).trim() || undefined;
  }
  const existing = named(projects, word ?? found.name);
  if (word?.startsWith("prj_") && !existing)
    throw new CliError("not_found", `no project with id ${word}`, 1);
  const title = word && !existing ? word : found.name;

  // which origins
  const wanted = [`http://localhost:${found.port}`, ...given];
  if (ask && !given.length) {
    const more = (
      await io.ask(
        "Production origin, e.g. https://app.example.com (Enter to skip): ",
      )
    ).trim();
    if (more) wanted.push(origin(more));
  }
  const origins = [...new Set(wanted)];
  const missing = existing
    ? origins.filter((o) => !(existing.allowedOrigins ?? []).includes(o))
    : origins;

  // which key (a project that is not there yet has none: the plan shows a placeholder)
  let values: Values | undefined;
  let keyless = !existing;
  if (existing) {
    try {
      values = await installOf(c, existing.id);
    } catch (e) {
      if (!(e instanceof CliError && e.code === "no_active_key")) throw e;
      keyless = true;
    }
  }
  if (!values) {
    const me = await meOf(c);
    if (!me.loaderUrl || !me.apiUrl)
      throw new CliError(
        "bad_response",
        "the API did not say where the Showbug script is loaded from: update the API, or use `showbug snippet`",
        1,
      );
    values = safe({ loader: me.loaderUrl, api: me.apiUrl, key: PLACEHOLDER });
  }

  const plan = planFiles(dir, found, values, yes);
  const work = !existing || keyless || missing.length > 0;
  const files = plan.changes.map((ch) => ({
    path: ch.path,
    action: ch.before === undefined ? "create" : "edit",
    diff: diffOf(ch),
  }));
  if (!work && !plan.changes.length) {
    return {
      ok: true,
      changed: false,
      alreadyInstalled: true,
      framework: found.kind,
      file: found.file,
      project: { id: existing?.id, name: existing?.name, status: "existing" },
      origins: { added: [], all: existing?.allowedOrigins ?? [] },
      files: [],
      notes: plan.notes,
    };
  }

  // With --yes nothing is asked, so the diff is shown once it is real (below); otherwise it is the plan to approve.
  const placeholder = !existing || keyless;
  const planned = !yes || dry;
  say(`Framework: ${LABEL[found.kind]}, ${found.file}`);
  say(
    `Project:   ${existing ? `${existing.name} (${existing.id}), existing` : `${title}, will be created`}${keyless && existing ? "; a key will be created" : ""}`,
  );
  if (missing.length) say(`Origins:   will allow ${missing.join(", ")}`);
  if (planned) {
    if (placeholder)
      say(`The key is created when you apply: ${PLACEHOLDER} stands in for it below.`);
    for (const f of files) say(`\n${f.diff}`);
    for (const n of plan.notes) say(`\n${n}`);
  }

  const result = (project: Row, changed: boolean, added: string[], list = files) => ({
    ok: true,
    dryRun: dry,
    changed,
    framework: found.kind,
    file: found.file,
    project,
    origins: { added, all: [...new Set([...(existing?.allowedOrigins ?? []), ...origins])] },
    files: list,
    notes: plan.notes,
  });
  if (dry)
    return result(
      { id: existing?.id ?? null, name: existing?.name ?? title, status: existing ? "existing" : "would_create" },
      false,
      [],
    );
  if (!yes) {
    if (!io.tty)
      throw usage(
        "nothing was changed: run again with --yes to apply this, or --dry-run to only look",
      );
    if (!/^y(es)?$/i.test((await io.ask("\nApply these changes? [y/N] ")).trim()))
      throw new CliError("aborted", "not confirmed, nothing was changed", 1);
  }

  // apply: the project and its origins first, then the files, with the key that now exists
  let project: Project;
  let created = false;
  if (existing) {
    project = existing;
    for (const o of missing)
      await c.client("POST", `${O}/projects/${project.id}/origins`, { body: { origin: o } });
  } else {
    project = (await c.client("POST", `${O}/projects`, {
      body: { name: title, allowedOrigins: origins },
      key: randomUUID(),
    })) as Project;
    created = true;
  }
  try {
    values = await installOf(c, project.id);
  } catch (e) {
    if (!(e instanceof CliError && e.code === "no_active_key")) throw e;
    await c.client("POST", `${O}/projects/${project.id}/keys`, {
      body: { label: "init" },
      key: randomUUID(),
    });
    values = await installOf(c, project.id);
  }
  const final = planFiles(dir, found, values, yes);
  try {
    for (const ch of final.changes) {
      const to = join(dir, ch.path);
      mkdirSync(dirname(to), { recursive: true });
      writeFileSync(to, ch.after);
    }
    // What was written, if the person has not seen exactly that: no plan was shown, or it had a stand-in key.
    if (!planned || placeholder)
      for (const ch of final.changes) say(`\n${diffOf(ch)}`);
  } catch (e) {
    throw new CliError(
      "write_failed",
      `project ${project.id} is set up but a file could not be written (${(e as Error).message}): run \`showbug snippet ${project.id}\` and add the snippet by hand`,
      1,
    );
  }
  return result(
    { id: project.id, name: project.name, status: created ? "created" : "existing" },
    true,
    created ? origins : missing,
    final.changes.map((ch) => ({
      path: ch.path,
      action: ch.before === undefined ? "create" : "edit",
      diff: diffOf(ch),
    })),
  );
}

/** What the person reads after `init`. */
export function showInit(d: unknown) {
  const r = d as Row;
  if (r.alreadyInstalled === true)
    return `Showbug is already installed in ${r.file}.${(r.notes as string[]).map((n) => `\n${n}`).join("")}`;
  const project = r.project as Row;
  const files = (r.files as Row[]).map(
    (f) => `${f.path} (${f.action === "create" ? "created" : "edited"})`,
  );
  const added = (r.origins as { added: string[] }).added;
  if (r.dryRun === true) return "\nDry run: nothing was changed.";
  const port = added.find((o) => o.startsWith("http://localhost:"));
  return [
    "",
    `Project:  ${project.name} (${project.id}), ${project.status}`,
    `Origins:  ${added.length ? `allowed ${added.join(", ")}` : "already allowed"}`,
    `Files:    ${files.join(", ") || "nothing to change"}`,
    "",
    `Next: start your app${port ? ` at ${port}` : ""}, click the Showbug button, then check the install with \`showbug doctor --project ${project.id}${port ? ` --url ${port}` : ""}\`.`,
    ...(r.notes as string[]),
  ].join("\n");
}

/** `snippet <project>`: the tag to paste, for a framework init cannot edit (or for a person who would rather). */
export async function snippet(c: Ctx): Promise<Row> {
  const framework = str(c.v.framework) ?? "html";
  if (!["html", "react", "next-app"].includes(framework))
    throw usage("--framework must be html, react or next-app");
  const { projects = [] } = (await c.client("GET", `/orgs/${await c.org()}/projects`)) as {
    projects?: Project[];
  };
  const project = named(projects, c.a.project);
  if (!project) throw new CliError("not_found", `no project '${c.a.project}'`, 1);
  const v = await installOf(c, project.id);
  const next = framework === "next-app";
  return {
    project: project.id,
    framework,
    publicKey: v.key,
    loaderUrl: v.loader,
    apiUrl: v.api,
    snippet: next
      ? [IMPORT_SCRIPT, "", ...nextTag(v)].join("\n")
      : htmlTag(v).join("\n"),
    ...(next && { env: `${ENV_KEY}=${v.key}` }),
  };
}

export function showSnippet(d: unknown) {
  const r = d as Row;
  return [
    String(r.snippet),
    ...(typeof r.env === "string" ? ["", `# .env.local (a public key, not a secret)`, r.env] : []),
  ].join("\n");
}
