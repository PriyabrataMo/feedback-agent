import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { AuthCard, AuthShell, AuthSkeleton } from "@/components/app/auth-card";
import { LocalTime } from "@/components/app/local-time";
import { readDeleted } from "@/lib/retention";

export const metadata: Metadata = {
  title: "Organisation scheduled for deletion",
};

function Deleted({ org, until }: { org: string | null; until: string | null }) {
  return (
    <AuthCard
      title="Organisation scheduled for deletion"
      description={
        until ? (
          <>
            It is hidden for everyone now and will be erased for good on{" "}
            <LocalTime iso={until} dateOnly />.
          </>
        ) : (
          "It is hidden for everyone now and will be erased for good when its grace period ends."
        )
      }
    >
      <div className="space-y-3 text-body">
        <p>
          <strong>To change your mind,</strong> contact support before then
          {org && (
            <>
              {" "}
              and give them this organisation ID:{" "}
              <code className="sb-code">{org}</code>
            </>
          )}
          . They can restore it until that day; after it nothing can.
        </p>
        <p className="text-muted-foreground">
          Its projects, SDK keys, members, integrations, sessions, recordings
          and audit log go with it. Tickets already created in Linear or GitHub
          stay where they are.
        </p>
      </div>
      <Link
        href="/dashboard"
        className="block text-center text-sm font-medium text-primary hover:underline"
      >
        Back to the dashboard
      </Link>
    </AuthCard>
  );
}

/**
 * Where deleting an organisation lands (app/actions.ts `deleteOrg`). The organisation is already hidden, so this
 * page reads nothing about it: the date and the id come in the address, and only when they have the shape of one.
 * The address is read inside the Suspense, like every other dynamic read of the dashboard.
 */
export default function DeletedPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  return (
    <AuthShell>
      <Suspense fallback={<AuthSkeleton />}>
        {searchParams.then((params) => (
          <Deleted {...readDeleted(params)} />
        ))}
      </Suspense>
    </AuthShell>
  );
}
