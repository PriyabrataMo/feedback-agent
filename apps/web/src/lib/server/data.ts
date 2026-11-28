import "server-only";

import { cache } from "react";
import { headers } from "next/headers";
import type { Me } from "@/lib/platform";
import { envUrl, load } from "./session";

/** The signed-in user and their organisations, fetched once per request however many components ask. */
export const getMe = cache(() => load<Me>("/me"));

/** Where this dashboard is served from: the origin customers load the SDK from. */
export async function publicOrigin(): Promise<string> {
  const fixed = process.env.APP_URL?.replace(/\/+$/, "");
  if (fixed) return fixed;
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host") ?? "localhost:3000";
  const proto =
    h.get("x-forwarded-proto") ??
    (host.startsWith("localhost") ? "http" : "https");
  return `${proto}://${host}`;
}

/** The API origin the SDK talks to from a customer's page (must be reachable from browsers). */
export const publicApiUrl = () =>
  envUrl("PUBLIC_API_URL", "NEXT_PUBLIC_API_URL");
