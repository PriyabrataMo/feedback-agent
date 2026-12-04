import Link from "next/link";
import { connection } from "next/server";
import { demoEnabled } from "@/lib/demo-enabled";

/** "Try the live demo", only where the demo is on (read at run time: one build serves every environment). */
export async function DemoCta({ className }: { className: string }) {
  await connection();
  if (!demoEnabled(process.env)) return null;
  return (
    <Link href="/demo" className={className}>
      Try the live demo
    </Link>
  );
}
