"use client";

import { Suspense } from "react";
import Link from "next/link";
import { ExternalLink, KeyRound } from "lucide-react";
import { NewTokenForm, TokensTable } from "@/components/app/api-tokens";
import {
  EmptyState,
  ListSkeleton,
  PageHeader,
  Section,
} from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

/** Opens in a new tab, so following it cannot lose a token that is on screen. */
function DocLink({
  href,
  children,
}: {
  href: string;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className="inline-flex items-center gap-1 font-medium text-primary hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      {children}
      <ExternalLink aria-hidden="true" className="size-3.5" />
      <span className="sr-only">(opens in a new tab)</span>
    </Link>
  );
}

function ManageTokens({ orgId, apiUrl }: { orgId: string; apiUrl: string }) {
  const { tokens, scopes } = useApi(Q.tokens(orgId));
  const active = tokens.filter((token) => token.status === "active").length;
  return (
    <>
      <Section
        title="Create a token"
        description="Name it after whatever will use it, give it only the permissions it needs and choose when it expires. You can revoke it at any time."
      >
        <NewTokenForm orgId={orgId} scopes={scopes} apiUrl={apiUrl} />
      </Section>

      <Section
        flush
        title="Tokens"
        description={`${active} active. Revoked and expired tokens stay listed.`}
      >
        {tokens.length === 0 ? (
          <div className="p-5">
            <EmptyState
              icon={<KeyRound />}
              title="No tokens yet"
              body="Create one above to let the CLI, a CI job or an AI agent work with this organisation."
            />
          </div>
        ) : (
          <TokensTable orgId={orgId} tokens={tokens} />
        )}
      </Section>
    </>
  );
}

export function TokensView({
  orgId,
  apiUrl,
}: {
  orgId: string;
  apiUrl: string;
}) {
  const { org } = useOrg(orgId);
  const back = (
    <LinkButton variant="outline" href={`/dashboard/${org.id}/settings`}>
      Back to settings
    </LinkButton>
  );

  if (!atLeast(org.role, "admin")) {
    return (
      <>
        <PageHeader
          title="API tokens"
          description="Credentials that let the Showbug CLI, CI jobs and AI agents work with an organisation."
        >
          {back}
        </PageHeader>
        <Section title="Only owners and admins can manage API tokens">
          <div className="space-y-4">
            <p className="max-w-3xl text-base text-muted-foreground">
              Your role in{" "}
              <strong className="text-foreground">{org.name}</strong> is{" "}
              <strong className="text-foreground">{org.role}</strong>. A token
              acts with the access of the person who creates it, so only an
              owner or admin can create, see or revoke one. Ask one of them to
              make a token for you, or to change your role.
            </p>
            <LinkButton variant="outline" href={`/dashboard/${org.id}/members`}>
              See who the admins are
            </LinkButton>
          </div>
        </Section>
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="API tokens"
        description={
          <>
            Let the Showbug CLI, CI jobs and AI agents work with this
            organisation without a browser sign-in. A token acts with the role
            of the person who creates it (never above admin), is shown once and
            expires. Read the{" "}
            <DocLink href="/docs/api-tokens">API tokens guide</DocLink> and the{" "}
            <DocLink href="/docs/cli">CLI guide</DocLink>.
          </>
        }
      >
        {back}
      </PageHeader>
      <Suspense fallback={<ListSkeleton />}>
        <ManageTokens orgId={org.id} apiUrl={apiUrl} />
      </Suspense>
    </>
  );
}
