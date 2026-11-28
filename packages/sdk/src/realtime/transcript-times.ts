/**
 * When each transcript line STARTED, from the realtime event stream. A transcript arrives only after
 * the speech is over (and a user's often after the agent has already answered), so the arrival time
 * is the wrong timestamp. User lines are matched by item_id to input_audio_buffer.speech_started;
 * agent lines by response_id to the moment their audio started playing.
 */
export type TimedLine = { role: "user" | "agent"; text: string; startedAt: number };

type RealtimeEvent = {
  type?: string;
  item_id?: string;
  response_id?: string;
  transcript?: string;
};

export function createTranscriptTimer(now: () => number = Date.now) {
  const userStart = new Map<string, number>();
  const agentAudio = new Map<string, number>(); // playback started (output_audio_buffer.started)
  const agentFirst = new Map<string, number>(); // first sign of the response, if playback never reported

  /** Feed every realtime event; returns a line when one is complete. */
  return (ev: RealtimeEvent): TimedLine | null => {
    const text = ev.transcript?.trim();
    switch (ev.type) {
      case "input_audio_buffer.speech_started":
        if (ev.item_id && !userStart.has(ev.item_id)) userStart.set(ev.item_id, now());
        return null;
      case "conversation.item.input_audio_transcription.completed": {
        const startedAt = (ev.item_id && userStart.get(ev.item_id)) || now();
        if (ev.item_id) userStart.delete(ev.item_id);
        return text ? { role: "user", text, startedAt } : null;
      }
      case "output_audio_buffer.started":
        if (ev.response_id && !agentAudio.has(ev.response_id)) agentAudio.set(ev.response_id, now());
        return null;
      // GA names first, beta names as fallback.
      case "response.output_audio_transcript.delta":
      case "response.audio_transcript.delta":
      case "response.output_audio.delta":
      case "response.audio.delta":
        if (ev.response_id && !agentFirst.has(ev.response_id)) agentFirst.set(ev.response_id, now());
        return null;
      case "response.output_audio_transcript.done":
      case "response.audio_transcript.done": {
        const id = ev.response_id;
        const startedAt = (id && (agentAudio.get(id) ?? agentFirst.get(id))) || now();
        if (id) {
          agentAudio.delete(id);
          agentFirst.delete(id);
        }
        return text ? { role: "agent", text, startedAt } : null;
      }
      default:
        return null;
    }
  };
}

/** Insert keeping the list ordered by `at`; equal times keep arrival order. */
export function insertByStart<T extends { at: number }>(lines: T[], line: T): void {
  let i = lines.length;
  while (i > 0 && lines[i - 1].at > line.at) i--;
  lines.splice(i, 0, line);
}
