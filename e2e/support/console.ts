import type { Page } from "@playwright/test";

/**
 * Every console error and uncaught exception the page reports from now on. The browser's own "Failed to load
 * resource" lines for a 4xx are console errors too, so a page that asks for what is not there shows up here.
 */
export function consoleErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}
