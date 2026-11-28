"use client";

import { Button } from "@/components/ui/button";

export default function DashboardError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="sb-app flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
      <div className="max-w-md space-y-4 text-center">
        <h1 className="font-display text-2xl font-bold tracking-tight">
          Something went wrong
        </h1>
        <p className="text-sm text-muted-foreground">
          The dashboard could not load this page. The Showbug API may be
          unreachable. Nothing was changed.
        </p>
        <Button onClick={reset}>Try again</Button>
      </div>
    </div>
  );
}
