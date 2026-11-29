"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";

/**
 * Keyboard shortcuts. The ones that are a single character (`/`, `j`, `g s`, `?`) can be turned off in the account
 * menu, because speech input and stray key presses set them off (WCAG 2.1.4). The choice is kept in this browser.
 * Shortcuts with Cmd or Ctrl (the command palette) always work.
 */
const KEY = "showbug:slash-shortcut";
const listeners = new Set<() => void>();
const read = () => {
  try {
    return localStorage.getItem(KEY) !== "off";
  } catch {
    return true;
  }
};

export function setOneKeyShortcuts(on: boolean) {
  try {
    if (on) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, "off");
  } catch {
    // Storage blocked: the choice lasts until the page is left.
  }
  listeners.forEach((listener) => listener());
}

export const useOneKeyShortcuts = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    read,
    () => true,
  );

/** Whether a key press is someone typing into a field, a menu or a dialog: shortcuts leave those alone. */
export const typing = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable ||
    /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) ||
    Boolean(target.closest('[role="dialog"],[role="menu"],[role="listbox"]')));

/** A press of one character with no modifier other than Shift, outside a field. */
export const plainKey = (event: KeyboardEvent) =>
  !event.metaKey &&
  !event.ctrlKey &&
  !event.altKey &&
  !event.defaultPrevented &&
  !event.isComposing &&
  !typing(event.target);

/**
 * Single-character shortcuts for as long as the component is on screen: `keys` maps a key (`event.key`) to what it
 * does, and the handler returns false to let the key through. They are off when the person turned them off.
 */
export function useOneKeys(
  keys: Record<string, (event: KeyboardEvent) => boolean | void>,
  enabled = true,
) {
  const on = useOneKeyShortcuts() && enabled;
  const latest = useRef(keys);
  useEffect(() => {
    latest.current = keys;
  });
  useEffect(() => {
    if (!on) return;
    function onKey(event: KeyboardEvent) {
      if (!plainKey(event)) return;
      const run = latest.current[event.key];
      if (run && run(event) !== false) event.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [on]);
}
