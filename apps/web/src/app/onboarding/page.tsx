import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { CreateOrgForm } from "@/components/app/auth-forms";
import { AuthCard, AuthShell, AuthSkeleton } from "@/components/app/auth-card";
import { getMe } from "@/lib/server/data";

export const metadata: Metadata = {
  title: "Create your organisation",
  robots: { index: false, follow: false },
};

async function Onboarding() {
  const me = await getMe();
  const first = me.orgs.length === 0;
  return (
    <AuthCard
      title={first ? "Create your organisation" : "New organisation"}
      description={
        first
          ? `Signed in as ${me.user.email}. An organisation holds your projects, their keys and your team.`
          : "A separate organisation has its own projects, keys and members."
      }
    >
      <CreateOrgForm />
      {first ? (
        <p className="text-xs text-muted-foreground">
          Joining an existing team instead? Ask an admin there for an invite
          link and open it while signed in as {me.user.email}.
        </p>
      ) : (
        <Link
          href="/dashboard"
          className="block text-center text-sm text-muted-foreground underline underline-offset-2"
        >
          Back to the dashboard
        </Link>
      )}
    </AuthCard>
  );
}

export default function OnboardingPage() {
  return (
    <AuthShell>
      <Suspense fallback={<AuthSkeleton />}>
        <Onboarding />
      </Suspense>
    </AuthShell>
  );
}
