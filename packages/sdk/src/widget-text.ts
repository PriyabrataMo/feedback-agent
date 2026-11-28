/** Pure helpers for the widget's words and options, kept out of loader.ts so they can be tested. */

/** What a visitor is told when the browser will not hand over the tab or the microphone: which one, and why. */
export function mediaMessage(
  step: "screen" | "mic",
  errorName?: string,
): string {
  if (step === "screen") {
    return errorName === "NotAllowedError" || errorName === "AbortError"
      ? "You didn't share the tab. Click Start recording and choose “This tab”."
      : "We couldn't start the screen share. Reload the page and try again.";
  }
  switch (errorName) {
    case "NotAllowedError":
    case "SecurityError":
      return "Microphone is blocked. Click the icon at the left of the address bar, allow the microphone, then try again.";
    case "NotFoundError":
      return "No microphone was found. Connect one, then try again.";
    case "NotReadableError":
      return "The microphone is busy in another app. Close it there, then try again.";
    default:
      return "We couldn't use the microphone. Try again.";
  }
}

/** 42 seconds as "0:42"; 180 as "3:00". */
export function clock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/** "0:42 of 3:00" while the limit is known, "0:42" before. */
export function elapsedLabel(elapsed: number, limit?: number): string {
  return limit ? `${clock(elapsed)} of ${clock(limit)}` : clock(elapsed);
}

/**
 * The widget's accent from `data-color`: a hex colour, with the text colour that reads on it (4.5:1 or better).
 * Anything else is ignored, so the attribute can never put arbitrary CSS into the page.
 */
export function parseAccent(
  value: string | undefined,
): { bg: string; fg: string } | null {
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec((value ?? "").trim())?.[1];
  if (!hex) return null;
  const full = hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex;
  const [r, g, b] = [0, 2, 4].map((i) => {
    const channel = parseInt(full.slice(i, i + 2), 16) / 255;
    return channel <= 0.03928
      ? channel / 12.92
      : ((channel + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  // Contrast with white is 1.05 / (L + 0.05); with near-black #111 it is (L + 0.05) / 0.056.
  return {
    bg: `#${full}`,
    fg:
      1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.056 ? "#fff" : "#111",
  };
}

/** `data-position`: the side the button sits on. Anything but "left" is the right. */
export const sideOf = (value: string | undefined): "left" | "right" =>
  value === "left" ? "left" : "right";
