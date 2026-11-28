import { isAgentError, isApiError, isStartError } from "./errors";
import type { EndReason, LiveStatus } from "./types";

/** Shown before anything is recorded. Do not weaken it: it is the reporter's informed consent. */
export const CONSENT_COPY =
  "You'll be asked to share this tab and your microphone. A voice assistant (powered by an AI provider) will ask a few questions. Your screen video, audio, a replay of the page, and recent console/network diagnostics are recorded so the team can fix the problem. Network bodies, headers, and URL query values are not recorded. Fields marked private are hidden from the replay only, not from the video.";

export const HOW_TO_STOP_COPY =
  "How to stop: press Done at any time, or stop sharing from your browser's toolbar. Cancel discards the recording.";

export const STATUS_LABELS: Record<LiveStatus, string> = {
  preparing: "Getting ready…",
  connecting: "Connecting…",
  listening: "Recording. Describe the problem.",
  "wrapping-up": "Wrapping up…",
  uploading: "Saving your report…",
};

export const WRONG_SURFACE_MESSAGE =
  "Share this browser tab, not a window or your whole screen.";
export const LOAD_FAILED_MESSAGE =
  "Showbug couldn't finish loading. Check your connection and try again.";
export const GENERIC_START_MESSAGE =
  "Something went wrong starting your report. Please try again.";
export const SESSION_GONE_MESSAGE =
  "Your report session ended unexpectedly, so we stopped recording. Please try again.";
export const SEND_FAILED_MESSAGE = "We couldn't send your report";
export const SEND_FAILED_HINT = "Check your connection, then try sending again.";

const errorName = (error: unknown): string =>
  typeof error === "object" && error !== null && "name" in error
    ? String((error as { name: unknown }).name)
    : "";

/** Plain-language reason for a refused or failed getDisplayMedia (`screen`) or getUserMedia (`mic`) call. */
export function mediaErrorMessage(
  stage: "screen" | "mic",
  error: unknown,
): string {
  const name = errorName(error);
  if (stage === "screen") {
    return name === "NotAllowedError"
      ? "Screen sharing was cancelled or blocked. To report a problem, share this browser tab when your browser asks."
      : "We couldn't start screen sharing. Please try again.";
  }
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Microphone access was blocked. Allow the microphone for this site in your browser, then try again.";
  if (name === "NotFoundError" || name === "OverconstrainedError")
    return "No microphone was found. Connect one, then try again.";
  if (name === "NotReadableError")
    return "Your microphone is in use by another app. Close it, then try again.";
  return "We couldn't start the microphone. Please try again.";
}

/** What the reporter reads when the tab or microphone could not be shared. */
export function startErrorMessage(error: unknown): string {
  if (!isStartError(error)) return GENERIC_START_MESSAGE;
  return error.stage === "surface"
    ? WRONG_SURFACE_MESSAGE
    : mediaErrorMessage(error.stage, error.cause);
}

/** What the reporter reads when POST /sessions fails. Never a status code or an endpoint name. */
export function apiErrorMessage(error: unknown): string {
  if (!isApiError(error)) return GENERIC_START_MESSAGE;
  if (error.status === 0) return "Can't reach Showbug. Check your connection.";
  if (error.status === 429)
    return "Too many reports right now. Try again in a few minutes.";
  if (error.status === 502)
    return "The voice assistant is unavailable. Try again shortly.";
  return GENERIC_START_MESSAGE;
}

/** The voice agent failed to connect, or dropped during the session. */
export function agentErrorMessage(error: unknown): string {
  return isAgentError(error) && error.stage === "lost"
    ? "The voice assistant disconnected, so we stopped recording. Please try again."
    : "We couldn't connect to the voice assistant. Check your connection and try again.";
}

/** The thank-you line, with a note when the report is not the whole story. */
export function sentMessage(
  endReason: EndReason,
  uploadFailures: number,
): string {
  const parts = ["Thank you! Your report was sent."];
  if (endReason === "timeout")
    parts.push(
      "The recording reached its time limit, so we stopped and sent what we had.",
    );
  else if (endReason === "share-stopped")
    parts.push("You stopped sharing, so we sent what we had.");
  if (uploadFailures > 0)
    parts.push("Part of the recording could not be uploaded.");
  return parts.join(" ");
}

export const timeLeftMessage = (seconds: number): string =>
  `${seconds} ${seconds === 1 ? "second" : "seconds"} left`;
