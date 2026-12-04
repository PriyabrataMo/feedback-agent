/** The demo's planted failing request: paying an invoice always answers 500. */
export function POST() {
  return Response.json(
    { error: "payment_processor_unavailable" },
    { status: 500 },
  );
}
