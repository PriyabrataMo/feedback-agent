import Link from "next/link";
import { connection } from "next/server";
import { demoHref } from "@/lib/demo-enabled";

/** "Try the live demo", only where there is one (read at run time: one build serves every environment). */
export async function DemoCta({ className }: { className: string }) {
  await connection();
  const href = demoHref(process.env);
  if (!href) return null;
  if (href !== "/demo")
    return (
      <a href={href} className={className}>
        Try the live demo
      </a>
    );
  return (
    <Link href={href} className={className}>
      Try the live demo
    </Link>
  );
}
