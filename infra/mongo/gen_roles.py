#!/usr/bin/env python3
"""
Writes infra/mongo/create-users.js: the mongosh script that creates the database users the app runs as.

    python3 infra/mongo/gen_roles.py            rewrite create-users.js
    python3 infra/mongo/gen_roles.py --check    exit 1 if create-users.js is out of date (for CI)
    python3 infra/mongo/gen_roles.py --table    print the roles and users as text; on Atlas, where the
                                                shell may not create users, enter these in the UI
    python3 infra/mongo/gen_roles.py --stdout   print the script instead of writing it

Needs Python 3.12 or newer and nothing else. It loads apps/api/app/db/specs.py by path, which imports
only the standard library, so no virtualenv and no MongoDB driver are involved.

Run it again whenever SPECS changes (a collection added, removed or made append-only), then run
create-users.js again: it updates the roles in place and leaves passwords alone.

Who gets what, in the API database ("showbug_app" unless SHOWBUG_DB says otherwise):

  showbug_migrator  Schema changes: create collections and indexes, change validators, keep the
                    migration ledger (schema_migrations). `python -m app.cli migrate` uses it. The
                    running API never does.
  showbug_api       What the running API needs: find, insert, update and remove on every collection,
                    except audit_events (find and insert only: the database itself keeps it
                    append-only, whatever the code does) and schema_migrations (find only: production
                    start-up reads it to refuse an out-of-date schema).
  showbug_operator  Optional. showbug_api plus remove on the append-only collections. Deleting an
                    organisation deletes its audit events, and no other role may.
  showbug_backup    Optional. The built-in `read` role on both databases, for mongodump. mongodump
                    lists collections and indexes, counts and reads every collection, which no other
                    role here may do: the API, operator and waitlist users are refused at
                    listCollections, the migrator at count.
  showbug_waitlist  The built-in `readWrite` role on the landing page's database ("showbug") and
                    nothing else: it cannot see the API's data.

There is no standing restore user. mongorestore needs readWrite on the target database, which is an
administrator's job (docs/deploy.md, "Backups and a restore drill").

The privileges are per collection, so a collection that SPECS does not list can be neither read nor
written by showbug_migrator, showbug_api or showbug_operator. (The migrator can still create one:
creating collections is a database-level privilege. showbug_backup reads the whole database, so a
backup includes it.) That is the point: a table created outside a migration is unusable until
someone looks.
"""

import argparse
import difflib
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

# This runs on whatever python3 the machine has, before the project's own Python is set up, so the
# check stays even though ruff (target py312) calls it dead.
if sys.version_info < (3, 12):  # noqa: UP036
    sys.exit("gen_roles.py needs Python 3.12 or newer (apps/api/pyproject.toml says >=3.12)")

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SPECS_PY = REPO / "apps/api/app/db/specs.py"
STATE_PY = REPO / "apps/api/app/state.py"
CONFIG_PY = REPO / "apps/api/app/config.py"
OUTPUT = HERE / "create-users.js"

DEFAULT_API_DB = "showbug_app"
# The landing page's waitlist. apps/api/app/state.py refuses to run the API against it.
WAITLIST_DB = "showbug"
AUTH_DB = "admin"

CRUD = ("find", "insert", "update", "remove")
APPEND_ONLY = ("find", "insert")
LEDGER_READ = ("find",)
LEDGER_WRITE = ("find", "insert", "update")
# Exactly what apps/api/app/db/ddl.py issues: listCollections (to ask whether a collection exists),
# create, collMod, createIndexes and dropIndexes. Nothing there lists indexes.
MIGRATOR_DATABASE_ACTIONS = (
    "createCollection",
    "createIndex",
    "dropIndex",
    "collMod",
    "listCollections",
)

KNOWN_KINDS = frozenset({"self", "org", "project", "identity", "internal"})


@dataclass(frozen=True)
class Grant:
    """`collection` is "" for every collection in the API database."""

    collection: str
    actions: tuple[str, ...]


@dataclass(frozen=True)
class Role:
    name: str
    purpose: str
    grants: tuple[Grant, ...]
    inherits: tuple[str, ...] = ()


@dataclass(frozen=True)
class User:
    name: str
    purpose: str
    # (role, database): the database is "AUTH", "API" or "WAITLIST", resolved by the script at run time.
    roles: tuple[tuple[str, str], ...]
    password_var: str
    required: bool


@dataclass(frozen=True)
class Policy:
    roles: tuple[Role, ...]
    users: tuple[User, ...]


class Refusal(Exception):
    pass


def load_specs() -> ModuleType:
    spec = importlib.util.spec_from_file_location("showbug_specs", SPECS_PY)
    if spec is None or spec.loader is None:
        raise Refusal(f"cannot load {SPECS_PY.relative_to(REPO)}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def build_policy(specs_module: ModuleType) -> Policy:
    """Fail closed: a collection kind this policy has never seen is a reason to stop and look."""
    kind = specs_module.Kind
    unknown = {k.value for k in kind} - KNOWN_KINDS
    if unknown:
        raise Refusal(
            f"specs.py has collection kinds this script does not know ({', '.join(sorted(unknown))}); "
            "decide what each role may do with them in gen_roles.py first"
        )
    specs = specs_module.SPECS
    ledgers = sorted(s.name for s in specs.values() if s.kind is kind.INTERNAL)
    if ledgers != ["schema_migrations"]:
        raise Refusal(
            f"expected exactly one internal collection, schema_migrations; specs.py has {ledgers}"
        )
    append_only = sorted(s.name for s in specs.values() if s.append_only)
    if "audit_events" not in append_only:
        raise Refusal("audit_events is no longer append-only in specs.py; review this policy")

    api: list[Grant] = []
    for s in sorted(specs.values(), key=lambda s: s.name):
        if s.kind is kind.INTERNAL:
            api.append(Grant(s.name, LEDGER_READ))
        elif s.append_only:
            api.append(Grant(s.name, APPEND_ONLY))
        else:
            api.append(Grant(s.name, CRUD))

    migrator = (
        Grant("", MIGRATOR_DATABASE_ACTIONS),
        *(Grant(name, LEDGER_WRITE) for name in ledgers),
    )
    operator = tuple(Grant(name, ("remove",)) for name in append_only)

    roles = (
        Role(
            "showbugMigrator",
            "schema changes and the migration ledger",
            migrator,
        ),
        Role("showbugApi", "the running API", tuple(api)),
        Role(
            "showbugOperator",
            "showbugApi plus deleting audit events, for organisation deletion",
            operator,
            inherits=("showbugApi",),
        ),
    )
    users = (
        User(
            "showbug_migrator",
            "python -m app.cli migrate",
            (("showbugMigrator", "AUTH"),),
            "SHOWBUG_MIGRATOR_PASSWORD",
            True,
        ),
        User(
            "showbug_api",
            "the API process (MONGODB_URI)",
            (("showbugApi", "AUTH"),),
            "SHOWBUG_API_PASSWORD",
            True,
        ),
        User(
            "showbug_waitlist",
            "the landing page's waitlist (apps/web MONGODB_URI)",
            (("readWrite", "WAITLIST"),),
            "SHOWBUG_WAITLIST_PASSWORD",
            True,
        ),
        User(
            "showbug_operator",
            "python -m app.cli delete-org (optional)",
            (("showbugOperator", "AUTH"),),
            "SHOWBUG_OPERATOR_PASSWORD",
            False,
        ),
        User(
            "showbug_backup",
            "scripts/backup-mongo.sh (optional)",
            (("read", "API"), ("read", "WAITLIST")),
            "SHOWBUG_BACKUP_PASSWORD",
            False,
        ),
    )
    return Policy(roles, users)


# --- rendering ------------------------------------------------------------------------------------


def js(value: str) -> str:
    """A JavaScript string literal. Names here are plain ASCII, so JSON quoting is exact."""
    return json.dumps(value)


def js_list(items: tuple[str, ...]) -> str:
    return "[" + ", ".join(js(i) for i in items) + "]"


def render_role_defs(policy: Policy) -> str:
    lines = ["const ROLE_DEFS = ["]
    for role in policy.roles:
        lines.append("  {")
        lines.append(f"    name: {js(role.name)},")
        lines.append(f"    // {role.purpose}")
        lines.append("    grants: [")
        for g in role.grants:
            lines.append(
                f"      {{ collection: {js(g.collection)}, actions: {js_list(g.actions)} }},"
            )
        lines.append("    ],")
        lines.append(f"    inherits: {js_list(role.inherits)},")
        lines.append("  },")
    lines.append("];")
    return "\n".join(lines)


def render_user_defs(policy: Policy) -> str:
    lines = ["const USER_DEFS = ["]
    for user in policy.users:
        roles = ", ".join(f"[{js(r)}, {js(db)}]" for r, db in user.roles)
        lines.append("  {")
        lines.append(f"    user: {js(user.name)},")
        lines.append(f"    // {user.purpose}")
        lines.append(f"    roles: [{roles}],")
        lines.append(f"    passwordVar: {js(user.password_var)},")
        lines.append(f"    required: {'true' if user.required else 'false'},")
        lines.append("  },")
    lines.append("];")
    return "\n".join(lines)


TEMPLATE = r"""// create-users.js
//
// GENERATED by infra/mongo/gen_roles.py from apps/api/app/db/specs.py. Do not edit it by hand: change
// the policy in gen_roles.py (or SPECS), then run `python3 infra/mongo/gen_roles.py`. In CI,
// `python3 infra/mongo/gen_roles.py --check` fails when this file is stale.
//
// Creates, or brings up to date, the custom roles and the database users the app runs as. All of them
// live in the `admin` database, as they do on Atlas, so a connection string needs `authSource=admin`.
// Run it again at any time: roles are replaced with what is below, a user's roles are updated, and a
// password changes only when its variable is set. Nothing is ever dropped.
//
// Who gets what is written at the top of gen_roles.py. `python3 infra/mongo/gen_roles.py --table`
// prints it as text.
//
// Run it as a user that may create users and roles (self-managed: the root user). Atlas does not let
// the shell do that: there the same roles and users are entered in the Atlas UI (docs/deploy.md).
//
//   export MONGODB_ADMIN_URI='mongodb://admin:...@host:27017/?authSource=admin'
//   export SHOWBUG_API_PASSWORD=... SHOWBUG_MIGRATOR_PASSWORD=... SHOWBUG_WAITLIST_PASSWORD=...
//   mongosh --nodb --quiet --file infra/mongo/create-users.js
//
// Nothing secret goes on the command line: the admin URI and every password come from the environment
// (mongosh's `process.env`), and none is printed.
//
// Environment
//   MONGODB_ADMIN_URI           required. A user that may create users and roles.
//   SHOWBUG_DB                  the API database. Default @@DEFAULT_API_DB@@. Never "@@WAITLIST_DB@@" (the waitlist's).
//   SHOWBUG_MIGRATOR_PASSWORD   showbug_migrator. Needed only while that user does not exist.
//   SHOWBUG_API_PASSWORD        showbug_api. Needed only while that user does not exist.
//   SHOWBUG_WAITLIST_PASSWORD   showbug_waitlist. Needed only while that user does not exist.
//   SHOWBUG_OPERATOR_PASSWORD   showbug_operator. Optional: the user is created only when this is set.
//   SHOWBUG_BACKUP_PASSWORD     showbug_backup. Optional: the user is created only when this is set.
//
// A password is 16 to 128 characters from A-Z a-z 0-9 . _ ~ - (so it can sit in a connection string
// without escaping) and differs from the others. `openssl rand -hex 24` makes one.

const env = process.env;

const AUTH_DB = "@@AUTH_DB@@";
const API_DB = env.SHOWBUG_DB || "@@DEFAULT_API_DB@@";
const WAITLIST_DB = "@@WAITLIST_DB@@";
const DBS = { AUTH: AUTH_DB, API: API_DB, WAITLIST: WAITLIST_DB };

@@ROLE_DEFS@@

@@USER_DEFS@@

const PASSWORD_PATTERN = /^[A-Za-z0-9._~-]{16,128}$/;

function die(message) {
  print("create-users: " + message);
  quit(1);
}

// Errors from the driver can quote a connection string. Never let one reach the screen with a password in it.
function redact(text) {
  return String(text).replace(/:\/\/[^@/\s]*@/g, "://***@");
}

function checkDatabaseName() {
  const reserved = [AUTH_DB, "local", "config", WAITLIST_DB];
  if (!/^[A-Za-z][A-Za-z0-9_-]{0,62}$/.test(API_DB)) {
    die("SHOWBUG_DB must be 1-63 characters: a letter, then letters, digits, _ or -");
  }
  if (reserved.includes(API_DB)) {
    die("SHOWBUG_DB must not be one of: " + reserved.join(", "));
  }
}

function readPasswords() {
  const passwords = {};
  for (const u of USER_DEFS) {
    const value = env[u.passwordVar];
    if (value === undefined || value === "") continue;
    if (!PASSWORD_PATTERN.test(value)) {
      die(u.passwordVar + " must be 16-128 characters from A-Z a-z 0-9 . _ ~ - (try: openssl rand -hex 24)");
    }
    passwords[u.passwordVar] = value;
  }
  const names = Object.keys(passwords);
  if (new Set(names.map((n) => passwords[n])).size !== names.length) {
    die("the passwords must all differ from each other");
  }
  return passwords;
}

function connectAsAdmin() {
  const uri = env.MONGODB_ADMIN_URI;
  if (!uri) die("MONGODB_ADMIN_URI is not set");
  try {
    return connect(uri).getSiblingDB(AUTH_DB);
  } catch (e) {
    return die("cannot connect with MONGODB_ADMIN_URI: " + redact(e.message));
  }
}

function explain(e) {
  const atlas =
    "\nIf this is MongoDB Atlas, the shell may not create users or roles: enter them in the Atlas UI" +
    "\n(`python3 infra/mongo/gen_roles.py --table` lists them; docs/deploy.md has the steps).";
  const refused = e.code === 13 || e.code === 115;
  // The server quotes the whole command, session id and cluster-time signature included. Keep the lead.
  const message = refused ? String(e.message).replace(/\s*\{[\s\S]*$/, "") : e.message;
  return redact(message) + (refused ? atlas : "");
}

function main() {
  checkDatabaseName();
  const passwords = readPasswords();
  const admin = connectAsAdmin();

  // Check everything that can be checked before changing anything.
  const exists = {};
  try {
    for (const u of USER_DEFS) exists[u.user] = admin.getUser(u.user) !== null;
  } catch (e) {
    die(explain(e));
  }
  const unset = USER_DEFS.filter((u) => u.required && !exists[u.user] && !passwords[u.passwordVar]);
  if (unset.length > 0) {
    die(
      "not set: " +
        unset.map((u) => u.passwordVar).join(", ") +
        " (needed to create " +
        unset.map((u) => u.user).join(", ") +
        ")"
    );
  }

  print("database " + API_DB + " (waitlist: " + WAITLIST_DB + "), users and roles in " + AUTH_DB);
  try {
    for (const def of ROLE_DEFS) {
      const privileges = def.grants.map((g) => ({
        resource: { db: API_DB, collection: g.collection },
        actions: g.actions,
      }));
      const roles = def.inherits.map((role) => ({ role: role, db: AUTH_DB }));
      if (admin.getRole(def.name) === null) {
        admin.createRole({ role: def.name, privileges: privileges, roles: roles });
        print("role  " + def.name + ": created");
      } else {
        admin.updateRole(def.name, { privileges: privileges, roles: roles });
        print("role  " + def.name + ": updated");
      }
    }
    for (const u of USER_DEFS) {
      const pwd = passwords[u.passwordVar];
      const roles = u.roles.map(([role, db]) => ({ role: role, db: DBS[db] }));
      if (!exists[u.user]) {
        if (!pwd) {
          print("user  " + u.user + ": skipped (" + u.passwordVar + " is not set)");
          continue;
        }
        admin.createUser({ user: u.user, pwd: pwd, roles: roles });
        print("user  " + u.user + ": created");
      } else {
        admin.updateUser(u.user, pwd ? { pwd: pwd, roles: roles } : { roles: roles });
        print("user  " + u.user + ": updated, password " + (pwd ? "changed" : "kept"));
      }
    }
  } catch (e) {
    die(explain(e));
  }
  print("done. Connection strings need the password and authSource=" + AUTH_DB + ", for example");
  print("  mongodb://showbug_api:<password>@<host>/?authSource=" + AUTH_DB + "   (MONGODB_DB=" + API_DB + ")");
}

main();
"""


def render(policy: Policy) -> str:
    text = (
        TEMPLATE.replace("@@ROLE_DEFS@@", render_role_defs(policy))
        .replace("@@USER_DEFS@@", render_user_defs(policy))
        .replace("@@DEFAULT_API_DB@@", DEFAULT_API_DB)
        .replace("@@WAITLIST_DB@@", WAITLIST_DB)
        .replace("@@AUTH_DB@@", AUTH_DB)
    )
    if "@@" in text:
        raise Refusal("internal error: a template placeholder was not filled")
    return text


def render_table(policy: Policy) -> str:
    where = {"AUTH": AUTH_DB, "API": DEFAULT_API_DB, "WAITLIST": WAITLIST_DB}
    out = [
        f"API database {DEFAULT_API_DB} (SHOWBUG_DB changes it), waitlist database {WAITLIST_DB},",
        f"roles and users live in {AUTH_DB}.",
        "",
        "Custom roles (create them first, parents before children)",
    ]
    for role in policy.roles:
        out.append("")
        out.append(f"  {role.name}  ({role.purpose})")
        for g in role.grants:
            target = (
                f"{DEFAULT_API_DB}.{g.collection}"
                if g.collection
                else f"{DEFAULT_API_DB} (all collections)"
            )
            out.append(f"    {target:<42} {', '.join(g.actions)}")
        if role.inherits:
            out.append(
                f"    inherits role{'s' if len(role.inherits) > 1 else ''}: {', '.join(role.inherits)}"
            )
    out += ["", "Database users (authentication database admin; password from SHOWBUG_*_PASSWORD)"]
    for user in policy.users:
        roles = ", ".join(f"{r} on {where[db]}" if db != "AUTH" else r for r, db in user.roles)
        need = "required" if user.required else "optional"
        out.append(f"  {user.name:<18} {roles}   [{need}; {user.purpose}]")
    return "\n".join(out) + "\n"


# --- consistency with the rest of the code ----------------------------------------------------------


def drift_warnings() -> list[str]:
    """Things this script copies from files it does not own. Wrong values here are worth a warning."""
    warnings: list[str] = []
    try:
        state = STATE_PY.read_text()
    except OSError:
        state = ""
    found = re.search(r'^WAITLIST_DATABASE\s*=\s*"([^"]+)"', state, re.MULTILINE)
    if found is None:
        warnings.append(
            f"cannot find WAITLIST_DATABASE in {STATE_PY.relative_to(REPO)}; "
            f"assuming the waitlist database is still {WAITLIST_DB!r}"
        )
    elif found.group(1) != WAITLIST_DB:
        raise Refusal(
            f"{STATE_PY.relative_to(REPO)} says the waitlist database is {found.group(1)!r}, "
            f"gen_roles.py says {WAITLIST_DB!r}: fix WAITLIST_DB in gen_roles.py"
        )
    try:
        config = CONFIG_PY.read_text()
    except OSError:
        config = ""
    if f'"{DEFAULT_API_DB}"' not in config:
        warnings.append(
            f"{CONFIG_PY.relative_to(REPO)} no longer mentions the default database {DEFAULT_API_DB!r}; "
            "check DEFAULT_API_DB in gen_roles.py"
        )
    return warnings


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Write infra/mongo/create-users.js from the collection table in specs.py.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="exit 1 if create-users.js is out of date"
    )
    mode.add_argument("--table", action="store_true", help="print the roles and users as text")
    mode.add_argument(
        "--stdout", action="store_true", help="print the script instead of writing it"
    )
    args = parser.parse_args(argv)

    try:
        policy = build_policy(load_specs())
        warnings = drift_warnings()
        script = render(policy)
    except Refusal as exc:
        print(f"gen_roles: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"gen_roles: warning: {warning}", file=sys.stderr)

    if args.table:
        sys.stdout.write(render_table(policy))
        return 0
    if args.stdout:
        sys.stdout.write(script)
        return 0
    if args.check:
        try:
            current = OUTPUT.read_text()
        except OSError:
            print(
                f"gen_roles: {OUTPUT.relative_to(REPO)} is missing: run gen_roles.py",
                file=sys.stderr,
            )
            return 1
        if current == script:
            print(f"ok: {OUTPUT.relative_to(REPO)} matches specs.py")
            return 0
        diff = difflib.unified_diff(
            current.splitlines(),
            script.splitlines(),
            "create-users.js (checked in)",
            "generated",
            lineterm="",
            n=1,
        )
        print("\n".join(list(diff)[:40]), file=sys.stderr)
        print(
            f"gen_roles: {OUTPUT.relative_to(REPO)} is out of date: run python3 infra/mongo/gen_roles.py",
            file=sys.stderr,
        )
        return 1
    OUTPUT.write_text(script)
    print(f"wrote {OUTPUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
