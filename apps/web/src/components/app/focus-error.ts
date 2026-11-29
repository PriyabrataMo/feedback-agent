import { useEffect, useRef } from "react";

/**
 * After a failed submit, puts the keyboard on what to fix: the first control marked invalid, else the submit
 * button (which was disabled while sending, so the focus had dropped to the page). `error` is the failure,
 * a new value each time. Returns the ref for the <form>.
 */
export function useFocusError<T extends HTMLElement = HTMLFormElement>(
  error: unknown,
) {
  const form = useRef<T>(null);
  useEffect(() => {
    if (!error) return;
    form.current
      ?.querySelector<HTMLElement>('[aria-invalid="true"], [type="submit"]')
      ?.focus();
  }, [error]);
  return form;
}
