import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { DemoSignIn, DevSignIn } from "@/components/app/auth-forms";
import {
  AuthCard,
  AuthShell,
  AuthSkeleton,
  GoogleButton,
} from "@/components/app/auth-card";
import { FormError } from "@/components/app/bits";
import { messageFor, safeNext, type Me } from "@/lib/platform";
import { googleConfigured } from "@/lib/server/google";
import { call, readToken } from "@/lib/server/session";

export const metadata: Metadata = {
  title: "Sign in",
  robots: { index: false, follow: false },
};

async function SignIn({
  searchParams,
}: {
  searchParams: PageProps<"/login">["searchParams"];
}) {
  const query = await searchParams;
  const next = safeNext(query.next);
  const error = typeof query.error === "string" ? query.error : null;

  // Already signed in (and the API still agrees): carry on to where they were going.
  const token = await readToken();
  if (token && !error && query.switch === undefined) {
    const me = await call<Me>("/me", { token }).catch(() => null);
    if (me) redirect(next);
  }

  const dev = process.env.NODE_ENV !== "production";
  const google = googleConfigured();
  const demo = await call<{ demo: boolean }>("/auth/methods")
    .then((methods) => methods.demo)
    .catch(() => false);
  return (
    <AuthCard
      title="Sign in to Showbug"
      description={
        google
          ? "Use your work Google account. A first sign-in creates your account; you set up or join an organisation next."
          : "Sign in to set up or open your organisation."
      }
    >
      <FormError message={error ? messageFor(error) : null} />
      {demo && <DemoSignIn next={next} />}
      {google ? (
        <GoogleButton next={next} />
      ) : demo ? null : (
        <p className="rounded-md bg-lz-yellow p-3 text-sm text-lz-yellow-fg">
          Google sign-in is not configured on this server. Set GOOGLE_CLIENT_ID
          and GOOGLE_CLIENT_SECRET (see docs/google-oauth.md).
        </p>
      )}
      {dev && (
        <div className="space-y-3 border-t border-border pt-5">
          <p className="text-sm font-semibold text-muted-foreground">
            Local development only
          </p>
          <DevSignIn next={next} />
        </div>
      )}
      {!google && (
        <p className="text-center text-sm text-muted-foreground">
          No account yet?{" "}
          <Link
            href="/#waitlist"
            className="font-medium text-primary underline-offset-2 hover:underline"
          >
            Join the waitlist
          </Link>
          .
        </p>
      )}
      <p className="text-center text-sm text-muted-foreground">
        By continuing you agree to use Showbug only on sites you operate.{" "}
        <Link
          href="/docs"
          className="font-medium text-primary underline-offset-2 hover:underline"
        >
          Read the integration guide
        </Link>
        .
      </p>
    </AuthCard>
  );
}

export default function LoginPage({ searchParams }: PageProps<"/login">) {
  return (
    <AuthShell>
      <Suspense fallback={<AuthSkeleton />}>
        <SignIn searchParams={searchParams} />
      </Suspense>
    </AuthShell>
  );
}
