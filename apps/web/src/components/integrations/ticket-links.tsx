"use client";

import { ExternalLink } from "lucide-react";
import { cn } from "@/lib/cn";
import { buttonVariants } from "@/components/ui/button";
import type { SessionDetail } from "@/lib/api";
import { PROVIDER_LABEL } from "./types";

type Link = { label: string; href: string };

/** One link for each issue the session made (Linear and GitHub each make their own), else the one it knows of. */
function links(session: SessionDetail): Link[] {
  const made = (session.tickets ?? []).flatMap((t) =>
    t.url
      ? [
          {
            label: `${PROVIDER_LABEL[t.kind]} issue${t.externalId ? ` ${t.externalId}` : ""}`,
            href: t.url,
          },
        ]
      : [],
  );
  if (made.length > 0) return made;
  return session.ticketUrl
    ? [{ label: "ticket", href: session.ticketUrl }]
    : [];
}

/** `header`: outline buttons for the top of the page. `inline`: plain links for the Ticket section. */
export function TicketLinks({
  session,
  variant,
}: {
  session: SessionDetail;
  variant: "header" | "inline";
}) {
  return links(session).map((link) => (
    <a
      key={link.href}
      href={link.href}
      target="_blank"
      rel="noreferrer noopener"
      className={
        variant === "header"
          ? cn(buttonVariants({ variant: "outline" }))
          : "inline-flex items-center gap-1.5 font-semibold text-primary hover:underline"
      }
    >
      Open {link.label}
      <ExternalLink aria-hidden="true" className="size-4" />
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  ));
}

export const hasTickets = (session: SessionDetail) => links(session).length > 0;
