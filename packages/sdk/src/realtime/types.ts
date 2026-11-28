import type { ClientSessionInfo, TranscriptSegment } from "../types";

export type RealtimeHandlers = {
  /** `startedAt` is the client clock (ms) when the speech started; absent means "now". */
  onTranscript: (segment: Omit<TranscriptSegment, "at"> & { startedAt?: number }) => void;
  /** The agent said goodbye, called end_session, and its closing audio has finished playing. */
  onEndRequested: () => void;
  /** Remote (agent) audio, so it can be mixed into the recording. */
  onRemoteStream: (stream: MediaStream) => void;
  /** Token usage reported by the provider for one finished response (raw provider shape). */
  onUsage: (usage: Record<string, unknown>) => void;
};

export interface RealtimeClient {
  /** Adds a screenshot to the agent's context without prompting a reply. */
  sendFrame(dataUrl: string): void;
  close(): void;
}

export type RealtimeConnector = (
  session: ClientSessionInfo,
  mic: MediaStream,
  handlers: RealtimeHandlers,
  /** First screen frame (JPEG data URL, or null if none became available in time); sent before the greeting. */
  initialFrame: Promise<string | null>,
  /** Sends the WebRTC offer to the API's relay, which opens the call, and returns the provider's answer. */
  exchange: (offer: string) => Promise<string>,
) => Promise<RealtimeClient>;
