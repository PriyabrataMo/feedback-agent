import type { SnippetTab } from "@/lib/snippets";

/**
 * What to do with an install snippet and how to tell it worked. The project page and the docs both show these words
 * next to the same code (`lib/snippets.ts`), so a reader never has to reconcile the two. Text between backticks is code.
 */
export const INSTALL_HINTS: Record<
  SnippetTab,
  { where: string; confirm: string }
> = {
  html: {
    where:
      "Paste it before `</body>` on every page where people should be able to report a problem.",
    confirm:
      "Reload the page. A “Report a problem” button appears at the bottom right. If it does not, open the browser console and look for a `[showbug]` message.",
  },
  next: {
    where:
      "Add the import and the `<Script>` to your root layout, `app/layout.tsx`, inside `<body>`. Keep the rest of your layout as it is.",
    confirm:
      "The tag is added in the browser after the page loads, so “View page source” does not show it. Open DevTools, Elements, and search for `data-key`, or look for `loader.js` in the Network tab. The button appears a moment after the page loads.",
  },
  react: {
    where:
      "Save it as a component and render `<Showbug />` once, near the root of your app. In the Next.js App Router, put `\"use client\";` at the top of the file.",
    confirm:
      "When the component mounts it adds a `<script data-showbug>` tag to `<body>`: find it in DevTools, Elements. The button appears at the bottom right.",
  },
};

/** A hint's sentence, with its backticked parts as inline code. */
export function InstallHint({
  tab,
  part,
}: {
  tab: SnippetTab;
  part: "where" | "confirm";
}) {
  return INSTALL_HINTS[tab][part]
    .split("`")
    .map((piece, i) =>
      i % 2 === 1 ? (
        <code
          key={i}
          className="sb-code rounded bg-muted px-1.5 py-0.5 text-[0.875em]"
        >
          {piece}
        </code>
      ) : (
        piece
      ),
    );
}
