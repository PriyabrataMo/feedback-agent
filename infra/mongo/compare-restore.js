// compare-restore.js
//
// Last step of a restore drill (docs/deploy.md, "Backups and a restore drill"): compare a database with the
// copy that `bun run restore:mongo` made of it. Read-only on both sides.
//
// For every collection of the source it prints the document count on each side and whether the index
// definitions and the collection options (the schema validator) are the same. Counts differ legitimately
// when the source was written to after the backup was taken; indexes and options must not.
//
//   ( set -a
//     . ~/secrets/showbug/prod-backup.env;  SRC_URI=$MONGODB_URI
//     . ~/secrets/showbug/drill.env;        DST_URI=$MONGODB_URI
//     SRC_DB=showbug_app  DST_DB=showbug_restore_check
//     mongosh --nodb --quiet --file infra/mongo/compare-restore.js )
//
// Nothing secret goes on the command line: both URIs come from the environment, and none is printed.
//
// Environment (all four are required)
//   SRC_URI, SRC_DB   the live database, read with the backup user (role `read`).
//   DST_URI, DST_DB   the restored copy, read with the drill user (role `readWrite` on that one database).
//
// Exit status: 0 the same, 1 a difference, 2 could not run.

const env = process.env;

function die(message) {
  print("compare-restore: " + message);
  quit(2);
}

// Errors from the driver can quote a connection string. Never let one reach the screen with a password in it.
function redact(text) {
  return String(text).replace(/:\/\/[^@/\s]*@/g, "://***@");
}

// The server quotes the whole command, session id and cluster-time signature included. Keep the lead.
function explain(e) {
  return redact(String(e.message).replace(/\s*\{[\s\S]*$/, ""));
}

function need(name) {
  const value = env[name];
  if (value === undefined || value === "") die(name + " is not set");
  return value;
}

function open(uriVar, dbVar) {
  const uri = need(uriVar);
  const name = need(dbVar);
  if (!/^[A-Za-z][A-Za-z0-9_-]{0,62}$/.test(name)) die(dbVar + " is not a plain database name");
  try {
    return connect(uri).getSiblingDB(name);
  } catch (e) {
    return die("cannot connect with " + uriVar + ": " + explain(e));
  }
}

function indexes(coll) {
  return coll
    .getIndexes()
    .map((i) =>
      [
        i.name,
        JSON.stringify(i.key),
        i.unique ? "unique" : "",
        i.sparse ? "sparse" : "",
        i.expireAfterSeconds === undefined ? "" : "ttl=" + i.expireAfterSeconds,
        i.partialFilterExpression ? "partial=" + EJSON.stringify(i.partialFilterExpression) : "",
        i.collation ? "collation=" + EJSON.stringify(i.collation) : "",
      ]
        .filter(Boolean)
        .join(" ")
    )
    .sort()
    .join(" | ");
}

function options(db, name) {
  const info = db.getCollectionInfos({ name: name })[0];
  return EJSON.stringify(info && info.options ? info.options : {});
}

function main() {
  const src = open("SRC_URI", "SRC_DB");
  const dst = open("DST_URI", "DST_DB");
  if (env.SRC_URI === env.DST_URI && env.SRC_DB === env.DST_DB) die("source and copy are the same database");

  let bad = 0;
  try {
    const user = (n) => !n.startsWith("system.");
    const srcNames = src.getCollectionNames().filter(user).sort();
    const dstNames = dst.getCollectionNames().filter(user).sort();
    print("collection".padEnd(22) + "source".padStart(8) + "copy".padStart(8) + "   indexes  options");
    for (const n of srcNames) {
      if (!dstNames.includes(n)) {
        bad++;
        print(n.padEnd(22) + String(src.getCollection(n).countDocuments({})).padStart(8) + "  MISSING from the copy");
        continue;
      }
      const s = src.getCollection(n);
      const d = dst.getCollection(n);
      const sc = s.countDocuments({});
      const dc = d.countDocuments({});
      const sameIndexes = indexes(s) === indexes(d);
      const sameOptions = options(src, n) === options(dst, n);
      if (sc !== dc || !sameIndexes || !sameOptions) bad++;
      print(
        n.padEnd(22) + String(sc).padStart(8) + String(dc).padStart(8) + "   " +
          (sameIndexes ? "same      " : "DIFFER    ") + (sameOptions ? "same" : "DIFFER") + (sc === dc ? "" : "   <- counts differ")
      );
    }
    const extra = dstNames.filter((n) => !srcNames.includes(n));
    if (extra.length > 0) {
      bad++;
      print("only in the copy: " + extra.join(", "));
    }
  } catch (e) {
    die(explain(e));
  }
  print(
    bad === 0
      ? "RESULT: " + env.DST_DB + " matches " + env.SRC_DB
      : "RESULT: " + bad + " collection(s) differ. Counts differ legitimately only where " + env.SRC_DB + " was written to after the backup."
  );
  quit(bad === 0 ? 0 : 1);
}

main();
