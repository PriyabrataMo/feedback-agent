import { MongoClient } from "mongodb";
import { DB_NAME, MONGODB_URI } from "./env";

export const hasDb = Boolean(MONGODB_URI);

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
      /** A tracker that refused the ticket: needs a live Linear or GitHub to happen for real. */
      ticketFailed?: string;
    },
  ) {
    const set: Record<string, unknown> = {};
    if (fields.ageDays !== undefined) {
      const then = new Date(Date.now() - fields.ageDays * 86_400_000);
      Object.assign(set, { started_at: then, ended_at: then });
    }
    if (fields.status) set.status = fields.status;
    if (fields.summary) set.summary = fields.summary;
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

  /** The waitlist has a database of its own: the sign-ups the landing page posts. */
  waitlist(email: string) {
    return this.db(`${DB_NAME}_waitlist`)
      .collection("waitlist")
      .countDocuments({ email: email.toLowerCase() });
  }

  async close() {
    await this.client?.close();
  }
}
