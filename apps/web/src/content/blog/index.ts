import { handoff } from "./handoff";
import { linear } from "./linear";
import { missingContext } from "./missing-context";
import { privacyChecklist } from "./privacy-checklist";
import { recordingVsReplay } from "./recording-vs-replay";

export type { Post } from "./types";

/** Newest first. The blog index, the post pages, the sitemap and llms.txt all read this list. */
export const POSTS = [
  missingContext,
  recordingVsReplay,
  linear,
  privacyChecklist,
  handoff,
];

export const post = (slug: string) => POSTS.find((p) => p.slug === slug);
