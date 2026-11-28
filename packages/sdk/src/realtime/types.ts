import type { ClientSessionInfo, TranscriptSegment } from "../types";

export type RealtimeHandlers = {
  onTranscript: (segment: Omit<TranscriptSegment, "at">) => void;
  /** The agent said goodbye, called end_session, and its closing audio has finished playing. */
  onEndRequested: () => void;
  /** Remote (agent) audio, so it can be mixed into the recording. */
  onRemoteStream: (stream: MediaStream) => void;
  /** After connecting only, and only for failures that end the conversation (the connection dropped, the provider failed). */
  onError: (error: Error) => void;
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
  /** Aborting gives up on a connection that is still being set up and releases everything it opened. */
  signal?: AbortSignal,
) => Promise<RealtimeClient>;
