import type { Page } from "@playwright/test";

/**
 * Text painted outside the box that holds it: for every visible element matching `boxes` (by default each cell of
 * the visible tables), how far its text reaches past its right edge. Only what is painted counts (an element that
 * clips its overflow stops the text at its own edge), so a cell that truncates with an ellipsis passes and one whose
 * text runs on into the next column fails. A box pushed past the edge of the element that scrolls or clips it (a table
 * wider than its card) fails too. Each entry names the box (a cell by its column header) and by how many
 * CSS px; an empty list means nothing spills.
 */
export const spills = (page: Page, boxes = "table tbody td") =>
  page.evaluate((boxes) => {
    const out: string[] = [];
    const name = (box: Element) => {
      if (box.tagName === "TD") {
        const row = box.parentElement!;
        const table = box.closest("table")!;
        const heads = Array.from(table.querySelectorAll("thead th"));
        const index = Array.from(row.children).indexOf(box);
        const rows = Array.from(table.querySelectorAll("tbody tr"));
        const head = heads[index]?.textContent?.trim() || `column ${index + 1}`;
        const first = heads.find((th) => th.textContent?.trim());
        return `${first?.textContent?.trim() ?? "table"} table, row ${rows.indexOf(row) + 1}, ${head}`;
      }
      return `${box.tagName.toLowerCase()} "${box.textContent?.trim().slice(0, 40)}"`;
    };
    for (const box of Array.from(document.querySelectorAll(boxes))) {
      if (!box.checkVisibility()) continue;
      const edge = box.getBoundingClientRect().right;
      let right = -Infinity;
      const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent?.trim() || !node.parentElement?.checkVisibility())
          continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        const text = range.getBoundingClientRect();
        // Text kept for screen readers only (sr-only) is a 1 px box that is not drawn.
        if (text.width <= 1) continue;
        let painted = text.right;
        for (
          let up: HTMLElement | null = node.parentElement;
          up && box.contains(up);
          up = up.parentElement
        )
          if (getComputedStyle(up).overflowX !== "visible") {
            painted = Math.min(painted, up.getBoundingClientRect().right);
            break;
          }
        right = Math.max(right, painted);
      }
      const by = Math.round((right - edge) * 10) / 10;
      if (by > 0.5) out.push(`${name(box)}: ${by} px outside`);
      // A table wider than its card scrolls sideways, and the columns past the edge are out of sight.
      for (let up = box.parentElement; up; up = up.parentElement)
        if (getComputedStyle(up).overflowX !== "visible") {
          const cut =
            Math.round(
              (box.getBoundingClientRect().right -
                up.getBoundingClientRect().right) *
                10,
            ) / 10;
          if (cut > 0.5)
            out.push(`${name(box)}: ${cut} px past the edge of its box`);
          break;
        }
    }
    return out;
  }, boxes);
