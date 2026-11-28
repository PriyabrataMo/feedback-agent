import type { Metadata } from "next";
import { AuthCard, AuthShell } from "@/components/app/auth-card";
import { LinkButton } from "@/components/app/link-button";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
  return (
    <AuthShell>
      <AuthCard
        title="Page not found"
        description="This page does not exist, or it has moved."
      >
        <LinkButton href="/" className="h-10 w-full">
          Go to the home page
        </LinkButton>
      </AuthCard>
    </AuthShell>
  );
}
