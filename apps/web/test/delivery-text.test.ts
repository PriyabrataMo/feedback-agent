import { expect, test } from "bun:test";
import { describeAction } from "../src/lib/audit-text";
import { friendlyError, lastErrorIsCurrent } from "../src/lib/delivery-text";

test("a delivery failure is put in words", () => {
  expect(friendlyError("webhook request failed: ReadError")).toBe(
    "The endpoint did not answer in time.",
  );
  expect(friendlyError("webhook request failed: ReadTimeout")).toBe(
    "The endpoint did not answer in time.",
  );
  expect(friendlyError("webhook request failed: ConnectError")).toBe(
    "Showbug could not reach the endpoint.",
  );
  expect(friendlyError("webhook request failed: SomethingElse")).toBe(
    "The request to the endpoint failed.",
  );
  expect(friendlyError("webhook returned HTTP 400")).toBe(
    "The endpoint answered with an error (HTTP 400).",
  );
  expect(friendlyError("the session no longer exists")).toBe(
    "The session was deleted before this was sent.",
  );
  expect(friendlyError("Linear access expired; reconnect Linear")).toBe(
    "Linear access expired; reconnect Linear",
  );
  expect(friendlyError("destination is not connected to an account")).toBe(
    "This destination has no connection. Remove it and add it again.",
  );
  expect(friendlyError("the linear connection needs to be reconnected")).toBe(
    "The connection needs to be reconnected in Settings → Integrations.",
  );
  expect(friendlyError(null)).toBe("");
});

test("the last error shows only while it is newer than the last success", () => {
  const health = (
    lastError: string | null,
    lastErrorAt: string | null,
    lastOkAt: string | null,
  ) => ({ lastError, lastErrorAt, lastOkAt });
  expect(
    lastErrorIsCurrent(
      health("boom", "2026-11-29T01:10:00Z", "2026-11-29T01:20:00Z"),
    ),
  ).toBe(false); // it worked since
  expect(
    lastErrorIsCurrent(
      health("boom", "2026-11-29T01:30:00Z", "2026-11-29T01:20:00Z"),
    ),
  ).toBe(true);
  expect(lastErrorIsCurrent(health("boom", "2026-11-29T01:30:00Z", null))).toBe(
    true,
  ); // never worked
  expect(lastErrorIsCurrent(health(null, null, "2026-11-29T01:20:00Z"))).toBe(
    false,
  );
});

test("an audit action reads as a sentence, and the code stays the tooltip's business", () => {
  expect(describeAction("project.updated")).toBe("Project updated");
  expect(describeAction("org.created")).toBe("Organisation created");
  expect(describeAction("member.role_changed")).toBe("Member role changed");
  expect(describeAction("api_token.created")).toBe("API token created");
  expect(describeAction("integration.tested")).toBe("Integration tested");
});

test("a Slack failure reads in words", () => {
  expect(friendlyError("slack returned HTTP 404 (no_service)")).toMatch(
    /no longer accepts this webhook/,
  );
  expect(friendlyError("slack returned HTTP 500")).toBe(
    "Slack answered with an error (HTTP 500).",
  );
  expect(friendlyError("slack request failed: ConnectError")).toBe(
    "Showbug could not reach Slack.",
  );
});
