"use client";

import { useEffect } from "react";

/** Who is signed in to your product. Sent with each report; every field is optional. */
export type ShowbugUser = {
  userId?: string;
  accountId?: string;
  plan?: string;
};

export type ShowbugProps = {
  /** The project's public key (pk_...), from the project page in the dashboard. */
  projectKey: string;
  /** Where reports are sent. Defaults to the origin the script is served from. */
  apiUrl?: string;
  /** The loader script. Defaults to the hosted one. */
  scriptUrl?: string;
  user?: ShowbugUser | null;
};

declare global {
  interface Window {
    Showbug?: { identify(user: ShowbugUser): void };
  }
}

const DEFAULT_SCRIPT_URL = "https://showbugai.com/sdk/loader.js";
const MARKER = "data-showbug";

/**
 * Adds the "Report a problem" button. Render it once, near the root of the app.
 * The widget draws itself outside the React tree and stays for the life of the page,
 * so unmounting this component does not remove it and the key cannot change without a reload.
 */
export function Showbug({
  projectKey,
  apiUrl,
  scriptUrl = DEFAULT_SCRIPT_URL,
  user,
}: ShowbugProps) {
  useEffect(() => {
    if (document.querySelector(`script[${MARKER}]`)) return;
    const script = document.createElement("script");
    script.src = scriptUrl;
    script.async = true;
    script.setAttribute(MARKER, "");
    script.dataset.key = projectKey;
    if (apiUrl) script.dataset.api = apiUrl;
    document.body.appendChild(script);
  }, [projectKey, apiUrl, scriptUrl]);

  const userId = user?.userId;
  const accountId = user?.accountId;
  const plan = user?.plan;
  useEffect(() => {
    if (userId === undefined && accountId === undefined && plan === undefined)
      return;
    const identify = () => window.Showbug?.identify({ userId, accountId, plan });
    identify();
    // The loader may still be downloading; identify again once it has run.
    const script = document.querySelector(`script[${MARKER}]`);
    script?.addEventListener("load", identify);
    return () => script?.removeEventListener("load", identify);
  }, [userId, accountId, plan]);

  return null;
}
