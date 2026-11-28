import { ThemeToggle } from "@/components/landing/theme-toggle";
import { Brand } from "./brand";

/** The centred card used by sign-in, onboarding and invite pages. */
export function AuthShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="sb-app flex min-h-screen flex-col bg-sidebar text-foreground">
      <header className="flex justify-end px-5 py-4 md:px-8">
        <ThemeToggle className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&_svg]:size-[18px]" />
      </header>
      <main className="flex flex-1 flex-col items-center px-5 pt-[4vh] pb-16">
        <Brand className="mb-8 text-2xl [&_svg]:size-8" />
        <div className="w-full max-w-[25rem]">{children}</div>
      </main>
    </div>
  );
}

export function AuthCard({
  title,
  description,
  children,
}: {
  title: string;
  description?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="rounded-lg border border-border bg-card px-8 py-9 shadow-[0_8px_24px_-6px_rgb(9_30_66/0.2)]">
      <h1 className="text-center text-xl font-semibold">{title}</h1>
      {description && (
        <p className="mt-2 text-center text-[0.9375rem] text-muted-foreground">
          {description}
        </p>
      )}
      <div className="mt-6 space-y-5">{children}</div>
    </div>
  );
}

export function AuthSkeleton() {
  return (
    <div
      className="h-72 animate-pulse rounded-lg border border-border bg-card"
      aria-busy="true"
      aria-label="Loading"
    />
  );
}

export function GoogleButton({ next }: { next: string }) {
  return (
    // A plain link: the start route sets a cookie and redirects, which must be a full navigation.
    <a
      href={`/api/auth/google/start?next=${encodeURIComponent(next)}`}
      className="flex h-10 w-full items-center justify-center gap-3 rounded-[3px] border border-input/60 bg-background text-[0.9375rem] font-semibold outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
    >
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-[18px]">
        <path
          fill="#4285F4"
          d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 0 1-2.2 3.32v2.77h3.57c2.08-1.92 3.27-4.74 3.27-8.1Z"
        />
        <path
          fill="#34A853"
          d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84A11 11 0 0 0 12 23Z"
        />
        <path
          fill="#FBBC05"
          d="M5.84 14.1a6.6 6.6 0 0 1 0-4.2V7.06H2.18a11 11 0 0 0 0 9.88l3.66-2.84Z"
        />
        <path
          fill="#EA4335"
          d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1A11 11 0 0 0 2.18 7.06l3.66 2.84C6.71 7.3 9.14 5.38 12 5.38Z"
        />
      </svg>
      Continue with Google
    </a>
  );
}
