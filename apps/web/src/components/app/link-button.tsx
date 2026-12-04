import Link from "next/link";
import { cn } from "@/lib/cn";
import type { VariantProps } from "class-variance-authority";
import { buttonVariants } from "@/components/ui/button";

/** A navigation link that looks like a button (a real <a>, so it opens in a new tab like one). */
export function LinkButton({
  href,
  variant,
  size,
  className,
  children,
}: {
  href: string;
  className?: string;
  children: React.ReactNode;
} & VariantProps<typeof buttonVariants>) {
  return (
    <Link
      href={href}
      className={cn(buttonVariants({ variant, size }), className)}
    >
      {children}
    </Link>
  );
}
