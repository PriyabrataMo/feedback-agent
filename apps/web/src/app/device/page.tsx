import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { AuthCard, AuthShell, AuthSkeleton } from "@/components/app/auth-card";
import { DeviceApproval, Outcome } from "@/components/app/device-approval";
import { LinkButton } from "@/components/app/link-button";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { messageFor, type DeviceRequest, type Me } from "@/lib/platform";
import { PlatformError, call, readToken, seg } from "@/lib/server/session";

export const metadata: Metadata = {
  title: "Approve a sign-in",
  robots: { index: false, follow: false },
  // The code in the address is a short-lived credential: it must not leave in a Referer header.
  referrer: "no-referrer",
};

// A plain props type: PageProps<"/device"> only exists once Next regenerates its route types.
type Props = {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

/** A plain GET form, so it works before the page is interactive and the code ends up in the address. */
function EnterCode({
  title,
  description,
}: {
  title: string;
  description: React.ReactNode;
}) {
  return (
    <AuthCard title={title} description={description}>
      <form action="/device" method="get" className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="device-code">Code</Label>
          <Input
            id="device-code"
            name="code"
            required
            maxLength={16}
            placeholder="ABCD-EFGH"
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            className="sb-code h-10 text-center tracking-widest uppercase"
          />
        </div>
        <Button type="submit" className="h-10 w-full">
          Continue
        </Button>
      </form>
    </AuthCard>
  );
}

/** The API refused the lookup: say why in words, and offer the box again. */
function Refused({ error }: { error: PlatformError }) {
  if (error.code === "expired_token")
    return (
      <EnterCode
        title="This code has expired"
        description={
          <>
            Run <code className="sb-code">showbug login</code> again for a new
            one, or enter another code.
          </>
        }
      />
    );
  if (error.status === 404)
    return (
      <EnterCode
        title="We do not recognise that code"
        description="Check the code your terminal shows and try again. A code works for ten minutes."
      />
    );
  return (
    <EnterCode title="That did not work" description={messageFor(error.code)} />
  );
}

async function Device({ searchParams }: Props) {
  const query = await searchParams;
  const code =
    typeof query.code === "string" ? query.code.trim().slice(0, 32) : "";
  // A visit from a terminal's link carries the code, so signing in comes back to it.
  const here = `/device${code ? `?code=${encodeURIComponent(code)}` : ""}`;
  const toSignIn = (error?: string) =>
    `/login?${error ? `error=${error}&` : ""}next=${encodeURIComponent(here)}`;

  const token = await readToken();
  if (!token) redirect(toSignIn());
  let me: Me;
  try {
    me = await call<Me>("/me", { token });
  } catch (error) {
    if (error instanceof PlatformError && error.status === 401)
      redirect(toSignIn("unauthenticated"));
    throw error;
  }

  if (!code)
    return (
      <EnterCode
        title="Sign in from your terminal"
        description="Enter the code your terminal is showing."
      />
    );

  let request: DeviceRequest;
  try {
    request = await call<DeviceRequest>(`/device/requests/${seg(code)}`, {
      token,
    });
  } catch (error) {
    if (error instanceof PlatformError) return <Refused error={error} />;
    throw error;
  }

  if (request.status !== "pending") return <Outcome state={request.status} />;
  if (request.orgs.length === 0)
    return (
      <AuthCard
        title="You cannot approve this here"
        description="Signing in a terminal gives it an API token, and only an owner or admin of an organisation can make one. Ask an owner or admin to run the login, or to make you an admin."
      >
        <LinkButton variant="outline" className="h-10 w-full" href="/dashboard">
          Go to the dashboard
        </LinkButton>
      </AuthCard>
    );
  return <DeviceApproval request={request} email={me.user.email} />;
}

export default function DevicePage({ searchParams }: Props) {
  return (
    <AuthShell>
      <Suspense fallback={<AuthSkeleton />}>
        <Device searchParams={searchParams} />
      </Suspense>
    </AuthShell>
  );
}
