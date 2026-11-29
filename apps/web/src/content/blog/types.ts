export type Post = {
  slug: string;
  title: string;
  description: string;
  /** ISO dates (YYYY-MM-DD). */
  published: string;
  updated: string;
  keywords: string[];
  /** Markdown, rendered by components/landing/markdown.tsx. */
  body: string;
};
