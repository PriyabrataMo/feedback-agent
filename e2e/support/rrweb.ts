type Node = Record<string, unknown>;

const el = (
  id: number,
  tagName: string,
  attributes: Record<string, string>,
  childNodes: Node[],
): Node => ({
  type: 2,
  id,
  tagName,
  attributes,
  childNodes,
});
const text = (id: number, textContent: string): Node => ({
  type: 3,
  id,
  textContent,
});

/**
 * A small, valid rrweb recording of a checkout page: three seconds, with a navigation, a console error and a
 * failed request on the way. Offsets from the first event: navigation 1500 ms, console error 2000, request 2500.
 */
export function replay(t0 = Date.now()) {
  const page: Node = {
    type: 0,
    id: 1,
    childNodes: [
      { type: 1, id: 2, name: "html", publicId: "", systemId: "" },
      el(3, "html", {}, [
        el(4, "head", {}, []),
        el(5, "body", {}, [
          el(6, "h1", {}, [text(7, "Checkout")]),
          el(8, "button", {}, [text(9, "Pay now")]),
        ]),
      ]),
    ],
  };
  const move = (at: number, x: number, y: number) => ({
    type: 3,
    timestamp: t0 + at,
    data: { source: 1, positions: [{ x, y, id: 8, timeOffset: 0 }] },
  });
  const custom = (
    at: number,
    tag: string,
    payload: Record<string, unknown>,
  ) => ({
    type: 5,
    timestamp: t0 + at,
    data: { tag, payload },
  });
  return [
    {
      type: 4,
      timestamp: t0,
      data: { href: "https://shop.test/checkout", width: 1024, height: 768 },
    },
    {
      type: 2,
      timestamp: t0 + 1,
      data: { node: page, initialOffset: { top: 0, left: 0 } },
    },
    move(1000, 120, 90),
    custom(1500, "navigation", {
      from: "https://shop.test/cart",
      to: "https://shop.test/checkout",
      title: "Checkout",
    }),
    custom(2000, "diagnostic:console", {
      level: "error",
      message: "TypeError: total is undefined",
      at: t0 + 2000,
    }),
    custom(2500, "diagnostic:network", {
      type: "fetch",
      method: "POST",
      url: "https://shop.test/api/pay",
      status: 500,
      durationMs: 120,
      at: t0 + 2500,
    }),
    move(3000, 300, 200),
  ];
}
