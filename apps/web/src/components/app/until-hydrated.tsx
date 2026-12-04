"use client";

import { useSyncExternalStore } from "react";
import { cn } from "@/lib/cn";

const subscribe = () => () => {};

/**
 * False on the server and until React has attached to the page in the browser. A control that takes input
 * waits for it: what is typed or chosen before then is dropped (React resets controlled fields when it hydrates),
 * and a form submitted before it reloads the page with its fields in the address.
 */
export const useHydrated = () =>
  useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );

/**
 * A `<form>` whose fields and buttons are disabled until the page is interactive. The fieldset is the box, so the
 * form's own classes (spacing, flex) go to it, and the form itself takes no space.
 */
export function Form({
  className,
  children,
  ...props
}: React.ComponentProps<"form">) {
  const hydrated = useHydrated();
  return (
    <form {...props} className="contents">
      <fieldset
        disabled={!hydrated}
        className={cn("m-0 min-w-0 border-0 p-0", className)}
      >
        {children}
      </fieldset>
    </form>
  );
}
