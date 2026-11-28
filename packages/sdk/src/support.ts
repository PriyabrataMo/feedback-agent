/** The parts of the browser the widget reads, so tests can pass a fake. */
export type SupportEnv = {
  isSecureContext?: boolean;
  navigator?: {
    mediaDevices?: { getDisplayMedia?: unknown; getUserMedia?: unknown };
  };
  MediaRecorder?: unknown;
  RTCPeerConnection?: unknown;
};

export type Support = { ok: true } | { ok: false; missing: string[] };

/** Whether this page and browser can record a report. Checks capabilities only, not the browser brand. */
export function detectSupport(
  env: SupportEnv = globalThis as unknown as SupportEnv,
): Support {
  const media = env.navigator?.mediaDevices;
  const missing: string[] = [];
  if (env.isSecureContext !== true) missing.push("a secure (HTTPS) page");
  if (typeof media?.getDisplayMedia !== "function")
    missing.push("screen capture");
  if (typeof media?.getUserMedia !== "function")
    missing.push("microphone access");
  if (typeof env.MediaRecorder !== "function") missing.push("MediaRecorder");
  if (typeof env.RTCPeerConnection !== "function") missing.push("WebRTC");
  return missing.length ? { ok: false, missing } : { ok: true };
}

/** The one console.info shown when the button is left out. */
export function unsupportedNotice(missing: string[]): string {
  return `[showbug] The report button is hidden: this page or browser is missing ${missing.join(", ")}. Showbug needs HTTPS (or localhost) and a desktop browser that supports screen capture, microphone access, MediaRecorder and WebRTC.`;
}
