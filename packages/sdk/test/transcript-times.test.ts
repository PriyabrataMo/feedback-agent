import { expect, test } from "bun:test";
import { createTranscriptTimer, insertByStart } from "../src/realtime/transcript-times";

test("a user line is stamped when speech started, not when its transcript arrived", () => {
  let clock = 0;
  const feed = createTranscriptTimer(() => clock);
  clock = 5_000;
  expect(feed({ type: "input_audio_buffer.speech_started", item_id: "u1" })).toBeNull();
  clock = 21_000;
  expect(
    feed({ type: "conversation.item.input_audio_transcription.completed", item_id: "u1", transcript: " search is broken " }),
  ).toEqual({ role: "user", text: "search is broken", startedAt: 5_000 });
});

test("an agent line is stamped when its audio started playing", () => {
  let clock = 0;
  const feed = createTranscriptTimer(() => clock);
  clock = 1_000;
  feed({ type: "response.output_audio_transcript.delta", response_id: "r1" });
  clock = 1_400;
  feed({ type: "output_audio_buffer.started", response_id: "r1" });
  clock = 4_000;
  expect(feed({ type: "response.output_audio_transcript.done", response_id: "r1", transcript: "Hello!" })).toEqual({
    role: "agent",
    text: "Hello!",
    startedAt: 1_400,
  });
});

test("falls back to the first delta, then to the arrival time", () => {
  let clock = 0;
  const feed = createTranscriptTimer(() => clock);
  clock = 2_000;
  feed({ type: "response.audio_transcript.delta", response_id: "r1" });
  clock = 6_000;
  expect(feed({ type: "response.audio_transcript.done", response_id: "r1", transcript: "Hi" })?.startedAt).toBe(2_000);
  clock = 9_000;
  expect(feed({ type: "response.audio_transcript.done", response_id: "r2", transcript: "Bye" })?.startedAt).toBe(9_000);
  expect(feed({ type: "conversation.item.input_audio_transcription.completed", item_id: "x", transcript: "ok" })?.startedAt).toBe(9_000);
});

test("empty transcripts produce no line; other events are ignored", () => {
  const feed = createTranscriptTimer(() => 1);
  expect(feed({ type: "conversation.item.input_audio_transcription.completed", item_id: "u", transcript: "  " })).toBeNull();
  expect(feed({ type: "response.done" })).toBeNull();
});

test("lines stay ordered by start time when a user transcript arrives after the agent's reply", () => {
  const lines: { at: number; text: string }[] = [];
  insertByStart(lines, { at: 4_000, text: "agent greeting" });
  insertByStart(lines, { at: 22_000, text: "agent reply" }); // arrives first
  insertByStart(lines, { at: 5_000, text: "user report" }); // started earlier, transcribed later
  insertByStart(lines, { at: 22_000, text: "same time, later arrival" });
  expect(lines.map((l) => l.text)).toEqual(["agent greeting", "user report", "agent reply", "same time, later arrival"]);
});
