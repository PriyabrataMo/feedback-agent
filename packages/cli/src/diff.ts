type Op = { t: " " | "-" | "+"; s: string };

const split = (text: string) => {
  const lines = text.split(/\r?\n/);
  if (lines[lines.length - 1] === "") lines.pop(); // a final newline ends the last line, it does not start one
  return lines;
};

/** The lines that differ, from the shortest edit between two line lists (an LCS over what is left after trimming). */
function ops(a: string[], b: string[]): Op[] {
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (
    tail < a.length - head &&
    tail < b.length - head &&
    a[a.length - 1 - tail] === b[b.length - 1 - tail]
  )
    tail++;
  const x = a.slice(head, a.length - tail);
  const y = b.slice(head, b.length - tail);
  const out: Op[] = a.slice(0, head).map((s) => ({ t: " ", s }));
  if (x.length * y.length > 4_000_000) {
    // Too big to align: show the middle as removed, then added.
    out.push(...x.map((s): Op => ({ t: "-", s })));
    out.push(...y.map((s): Op => ({ t: "+", s })));
  } else {
    const lcs = Array.from({ length: x.length + 1 }, () => new Uint32Array(y.length + 1));
    for (let i = x.length - 1; i >= 0; i--)
      for (let j = y.length - 1; j >= 0; j--)
        lcs[i][j] =
          x[i] === y[j]
            ? lcs[i + 1][j + 1] + 1
            : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    let i = 0;
    let j = 0;
    while (i < x.length || j < y.length) {
      if (i < x.length && j < y.length && x[i] === y[j]) {
        out.push({ t: " ", s: x[i++] });
        j++;
      } else if (
        i < x.length &&
        (j === y.length || lcs[i + 1][j] >= lcs[i][j + 1])
      )
        out.push({ t: "-", s: x[i++] }); // removals before additions, as git shows a changed line
      else out.push({ t: "+", s: y[j++] });
    }
  }
  out.push(...a.slice(a.length - tail).map((s): Op => ({ t: " ", s })));
  return out;
}

const range = (start: number, len: number) =>
  len === 1 ? `${start}` : `${start},${len}`;

/** A git-style unified diff of one file; `before` undefined is a new file. Empty when nothing differs. */
export function unifiedDiff(
  path: string,
  before: string | undefined,
  after: string,
  context = 3,
): string {
  const list = ops(before === undefined ? [] : split(before), split(after));
  const changed = list.flatMap((o, i) => (o.t === " " ? [] : [i]));
  if (!changed.length) return "";
  const hunks: [number, number][] = [];
  for (const i of changed) {
    const lo = Math.max(0, i - context);
    const hi = Math.min(list.length, i + context + 1);
    const last = hunks[hunks.length - 1];
    if (last && lo <= last[1]) last[1] = Math.max(last[1], hi);
    else hunks.push([lo, hi]);
  }
  const text = [
    before === undefined ? "--- /dev/null" : `--- a/${path}`,
    `+++ b/${path}`,
  ];
  for (const [lo, hi] of hunks) {
    const body = list.slice(lo, hi);
    const aBefore = list.slice(0, lo).filter((o) => o.t !== "+").length;
    const bBefore = list.slice(0, lo).filter((o) => o.t !== "-").length;
    const aLen = body.filter((o) => o.t !== "+").length;
    const bLen = body.filter((o) => o.t !== "-").length;
    text.push(
      `@@ -${range(aLen ? aBefore + 1 : aBefore, aLen)} +${range(bLen ? bBefore + 1 : bBefore, bLen)} @@`,
      ...body.map((o) => `${o.t}${o.s}`),
    );
  }
  return text.join("\n");
}
