import type { Metadata } from "next";
import { Suspense } from "react";
import { AcceptInvite } from "@/components/app/auth-forms";
import { AuthCard, AuthShell, AuthSkeleton } from "@/components/app/auth-card";
import { LocalTime } from "@/components/app/local-time";
import { LinkButton } from "@/components/app/link-button";
import type { InvitePreview, Me } from "@/lib/platform";
import { call, readToken, seg } from "@/lib/server/session";

export const metadata: Metadata = {
  title: "Join an organisation",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

async function Invite({
  params,
}: {
  params: PageProps<"/invite/[token]">["params"];
}) {
  const { token } = await params;
  const invite = await call<InvitePreview>(`/invites/${seg(token)}`).catch(
    () => null,
  );
  if (!invite) {
    return (
      <AuthCard
        title="This invite is not valid"
        description="It may have expired, been revoked or already been used. Ask the person who invited you for a new link."
      >
        <LinkButton variant="outline" className="h-10 w-full" href="/dashboard">
          Go to the dashboard
        </LinkButton>
      </AuthCard>
    );
  }

  const session = await readToken();
  const me = session
    ? await call<Me>("/me", { token: session }).catch(() => null)
    : null;
  const here = `/invite/${seg(token)}`;
  const wrongAccount =
    me && me.user.email.toLowerCase() !== invite.email.toLowerCase();

  return (
    <AuthCard
      title={`Join ${invite.orgName}`}
      description={
        <>
          You were invited as <strong>{invite.email}</strong> with the{" "}
          <strong>{invite.role}</strong> role. The invite expires on{" "}
          <LocalTime iso={invite.expiresAt} dateOnly />.
        </>
      }
    >
      {!me ? (
        <LinkButton
          className="h-10 w-full"
          href={`/login?next=${encodeURIComponent(here)}`}
        >
          Sign in to accept
        </LinkButton>
      ) : wrongAccount ? (
        <>
          <p role="alert" className="text-sm text-destructive">
            You are signed in as {me.user.email}. This invite can only be
            accepted by {invite.email}.
          </p>
          <LinkButton
            variant="outline"
            className="h-10 w-full"
            href={`/login?switch=1&next=${encodeURIComponent(here)}`}
          >
            Sign in with another account
          </LinkButton>
        </>
      ) : (
        <AcceptInvite token={token} />
      )}
    </AuthCard>
  );
}

export default function InvitePage({ params }: PageProps<"/invite/[token]">) {
  return (
    <AuthShell>
      <Suspense fallback={<AuthSkeleton />}>
        <Invite params={params} />
      </Suspense>
    </AuthShell>
  );
}
