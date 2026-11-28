"use client";

import { LocalTime } from "@/components/app/local-time";
import { friendlyError } from "@/lib/delivery-text";
import type { TestOutcome } from "./types";

/**
 * How the last test went, kept with the thing that was tested, so it is still there after the toast is gone and
 * for everyone who opens the page. A live region: a test run from this page is announced.
 */
export function TestLine({ test }: { test: TestOutcome | null }) {
  return (
    <p
      role="status"
      className={
        test && !test.ok
          ? "text-sm text-destructive"
          : "text-sm text-muted-foreground"
      }
    >
      {!test ? (
        "Not tested yet."
      ) : test.ok ? (
        <>
          Last test passed
          {test.code ? ` (HTTP ${test.code})` : ""} in {test.latencyMs} ms,{" "}
          <LocalTime iso={test.at} />
        </>
      ) : (
        <>
          Last test failed <LocalTime iso={test.at} />:{" "}
          {friendlyError(test.error) || "no answer"}
        </>
      )}
    </p>
  );
}
