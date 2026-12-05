import { createCn } from "cn/config";

/**
 * `cn` that knows the app's type scale (`--text-*` in globals.css). The stock one reads `text-caption` as a colour,
 * so `cn("text-caption", "text-muted-foreground")` dropped the size and the text inherited its parent's.
 */
export const cn = createCn({
  extend: {
    theme: {
      text: ["display", "title", "body", "body-lg", "label", "caption", "mono"],
    },
  },
});
