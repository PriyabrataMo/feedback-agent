import type { Metadata } from "next";
import { QueryProvider } from "@/components/app/query-provider";

export const metadata: Metadata = {
  title: { default: "Dashboard", template: "%s · Showbug" },
  robots: { index: false, follow: false, noarchive: true },
};

export default function DashboardLayout({
  children,
}: LayoutProps<"/dashboard">) {
  return <QueryProvider>{children}</QueryProvider>;
}
