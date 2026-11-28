import Link from "next/link";
import { cn } from "cn";

export function Mark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={className}
      fill="none"
    >
      <path
        d="M5 11V5h6M21 5h6v6M27 21v6h-6M11 27H5v-6"
        stroke="var(--sb-mark)"
        strokeWidth="2.6"
        strokeLinecap="square"
      />
      <circle cx="16" cy="16" r="4.4" fill="var(--sb-rec)" />
    </svg>
  );
}

export function Brand({
  href = "/",
  className,
}: {
  href?: string;
  className?: string;
}) {
  return (
    <Link
      href={href}
      aria-label="Showbug home"
      className={cn(
        "flex w-fit items-center gap-2 rounded-md font-display text-lg font-bold tracking-tight outline-none focus-visible:ring-3 focus-visible:ring-ring/60",
        className,
      )}
    >
      <Mark className="size-6" />
      Showbug
    </Link>
  );
}
