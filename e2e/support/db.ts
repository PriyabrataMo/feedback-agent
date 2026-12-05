import { createHash, randomBytes } from "node:crypto";
import { MongoClient } from "mongodb";
import { DB_NAME, MONGODB_URI } from "./env";

export const hasDb = Boolean(MONGODB_URI);

/** One session to seed: what the list shows and filters by. */
export type Seeded = {
  /** How long ago it started, in minutes. */
  minutesAgo: number;
  reporter?: string;
  status?: "active" | "ended" | "abandoned";
  url?: string;
  summary?: string;
};

/**
 * Reaching into the stack's database, for what no public route can do: the server stamps a session's time
 * itself, and only a sweeper abandons one. It connects on first use, so a run without a database is fine until
 * a test that needs one.
 */
export class TestDb {
  private client?: MongoClient;

  private db(name = DB_NAME) {
    if (!MONGODB_URI)
      throw new Error(
        "This test needs the stack's database: set E2E_MONGODB_URI",
      );
    return (this.client ??= new MongoClient(MONGODB_URI)).db(name);
  }

  async adjust(
    sessionId: string,
    fields: {
      ageDays?: number;
      status?: "abandoned";
      summary?: string;
      /** The title the summary wrote. Every ended session is drafted on its own, so seed a title to pin the one shown. */
      title?: string;
      /** A tracker that refused the ticket: needs a live Linear or GitHub to happen for real. */
      ticketFailed?: string;
      /** Where it came from, as the widget and the server record it (browser, os, release, page…). */
      env?: Record<string, string>;
      /** The severity the summary gave it: the e2e stack has no model to rate one. */
      severity?: "critical" | "high" | "medium" | "low";
    },
  ) {
    const set: Record<string, unknown> = {};
    if (fields.ageDays !== undefined) {
      const then = new Date(Date.now() - fields.ageDays * 86_400_000);
      Object.assign(set, { started_at: then, ended_at: then });
    }
    if (fields.status) set.status = fields.status;
    if (fields.summary) set.summary = fields.summary;
    if (fields.title) set["ticket_draft.title"] = fields.title;
    if (fields.env) set.env = fields.env;
    if (fields.severity) set["ticket_draft.severity"] = fields.severity;
    if (fields.ticketFailed) {
      Object.assign(set, {
        ticket_status: "failed",
        ticket_error: fields.ticketFailed,
      });
    }
    const { matchedCount } = await this.db()
      .collection("sessions")
      .updateOne({ _id: sessionId as never }, { $set: set });
    if (matchedCount !== 1)
      throw new Error(`no session ${sessionId} in ${DB_NAME}`);
  }

  /**
   * Many sessions at once, as the API stores them. The API limits how many one visitor may start, and a list
   * that pages needs more than a page. Returns their ids, in the order given.
   */
  async seed(
    orgId: string,
    projectId: string,
    rows: Seeded[],
  ): Promise<string[]> {
    const ids = rows.map(() => `ses_${randomBytes(8).toString("hex")}`);
    const docs = rows.map((row, i) => {
      const started = new Date(Date.now() - row.minutesAgo * 60_000);
      const status = row.status ?? "ended";
      return {
        _id: ids[i]!,
        org_id: orgId,
        project_id: projectId,
        prefix: `${orgId}/${projectId}/${ids[i]}`,
        session_token_hash: randomBytes(32).toString("hex"),
        status,
        started_at: started,
        deadline_at: new Date(started.getTime() + 180_000),
        ended_at:
          status === "active" ? null : new Date(started.getTime() + 60_000),
        url: row.url ?? "https://shop.test/",
        end_user: row.reporter ? { userId: row.reporter } : null,
        summary: row.summary ?? null,
        transcript: [],
        ticket_status: status === "ended" ? "skipped" : null,
      };
    });
    await this.db()
      .collection("sessions")
      .insertMany(docs as never);
    return ids;
  }

  /** The notice emails queued for an address, not its invitations (the stack logs mail; nothing is sent). */
  async emails(to: string) {
    return this.db()
      .collection("email_jobs")
      .find({ to: to.toLowerCase(), kind: { $ne: "invite" } })
      .sort({ created_at: 1 })
      .project<{ kind: string; data: Record<string, string> }>({
        _id: 0,
        kind: 1,
        data: 1,
      })
      .toArray();
  }

  /** The waitlist has a database of its own: the sign-ups the landing page posts. */
  waitlist(email: string) {
    return this.db(`${DB_NAME}_waitlist`)
      .collection("waitlist")
      .countDocuments({ email: email.toLowerCase() });
  }

  /** The sign-up as stored (null when there is none), to check what the form sent and not only that a row exists. */
  waitlistEntry(email: string) {
    return this.db(`${DB_NAME}_waitlist`)
      .collection("waitlist")
      .findOne({ email: email.toLowerCase() });
  }

  /** A terminal's sign-in request whose ten minutes are over: the server stamps its expiry itself. */
  async expireDeviceCode(deviceCode: string) {
    const id = createHash("sha256").update(deviceCode).digest("hex");
    const { matchedCount } = await this.db()
      .collection("device_codes")
      .updateOne(
        { _id: id as never },
        { $set: { expires_at: new Date(Date.now() - 60_000) } },
      );
    if (matchedCount !== 1) throw new Error("no such device code");
  }

  /**
   * A retention longer than an owner may pick, as the operator's `python -m app.cli set-retention` stores it (that
   * command's own tests are apps/api/tests/test_lifecycle.py): the dashboard has no way to set one.
   */
  async setRetention(orgId: string, days: number) {
    const { matchedCount } = await this.db()
      .collection("orgs")
      .updateOne(
        { _id: orgId as never },
        { $set: { retention_days: days, updated_at: new Date() } },
      );
    if (matchedCount !== 1) throw new Error(`no org ${orgId} in ${DB_NAME}`);
  }

  /**
   * A plan and a month's usage rollup, as the API's usage events add them up (apps/api/app/tenancy/usage.py). A
   * month of reports takes a month to record; its counting has API tests (test_usage.py), this seeds what it sums to.
   */
  async seedUsage(
    orgId: string,
    plan: string,
    months: {
      period: string;
      reports: number;
      sessions: number;
      voiceSeconds: number;
      storageBytes: number;
      deliveries: number;
      projectId: string;
    }[],
  ) {
    const db = this.db();
    await db
      .collection("orgs")
      .updateOne({ _id: orgId as never }, { $set: { plan_id: plan } });
    for (const m of months) {
      const [year, month] = m.period.split("-").map(Number);
      const counters = {
        sessions: m.sessions,
        voice_calls: m.reports,
        voice_seconds: m.voiceSeconds,
        reports: m.reports,
        storage_bytes: m.storageBytes,
        deliveries: m.deliveries,
      };
      await db.collection("usage_periods").replaceOne(
        { _id: `${orgId}:${m.period}` as never },
        {
          org_id: orgId,
          period: m.period,
          period_start: new Date(Date.UTC(year!, month! - 1, 1)),
          period_end: new Date(Date.UTC(year!, month!, 1)),
          updated_at: new Date(),
          ...counters,
          by_project: { [m.projectId]: counters },
        },
        { upsert: true },
      );
    }
  }

  async close() {
    await this.client?.close();
  }
}
