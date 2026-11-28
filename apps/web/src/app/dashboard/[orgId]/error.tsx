"use client";

import { useQueryClient } from "@tanstack/react-query";
import { EmptyState } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { Button } from "@/components/ui/button";
import { messageFor } from "@/lib/platform";
import { ApiError } from "@/lib/query/fetcher";

/** A page of an organisation that could not load. The navigation around it stays, so the user can go elsewhere. */
export default function OrgError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const client = useQueryClient();
  const missing = error instanceof ApiError && error.status === 404;
  return (
    <EmptyState
      title={missing ? "Not found" : "Something went wrong"}
      body={
        missing
          ? messageFor("not_found")
          : "The dashboard could not load this page. The Showbug API may be unreachable. Nothing was changed."
      }
    >
      {missing ? (
        <LinkButton href="/dashboard">Back to the dashboard</LinkButton>
      ) : (
        <Button
          onClick={() => {
            // A failed read stays failed in the cache until it is cleared; ask again from the start.
            void client.resetQueries({
              predicate: (query) => query.state.status === "error",
            });
            reset();
          }}
        >
          Try again
        </Button>
      )}
    </EmptyState>
  );
}
