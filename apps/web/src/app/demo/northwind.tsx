"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";

/**
 * "Northwind Billing", the sample app of the public demo. It has three planted bugs, each of which leaves real
 * evidence in the report: Pay invoice fails its request (a 500), Download PDF throws (a console error), and the
 * total of the open invoice does not add up.
 */

const INVOICES = [
  {
    id: "INV-1042",
    customer: "Contoso Ltd",
    due: "Dec 12",
    amount: 18500,
    status: "Open",
  },
  {
    id: "INV-1041",
    customer: "Fabrikam Inc",
    due: "Nov 30",
    amount: 64000,
    status: "Paid",
  },
  {
    id: "INV-1040",
    customer: "Tailspin Toys",
    due: "Nov 18",
    amount: 9900,
    status: "Paid",
  },
] as const;

const LINES = [
  { item: "Team plan, 5 seats", amount: 12000 },
  { item: "Extra storage", amount: 4500 },
  { item: "Priority support", amount: 3000 },
];

const money = (cents: number) =>
  (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });

export function Northwind() {
  const [notice, setNotice] = useState<string | null>(null);
  const [paying, setPaying] = useState(false);

  async function pay() {
    setPaying(true);
    setNotice(null);
    try {
      const res = await fetch("/demo/api/pay", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ invoice: "INV-1042" }),
      });
      if (!res.ok) {
        console.error(
          `Payment failed for INV-1042: HTTP ${res.status} from /demo/api/pay`,
        );
        setNotice("Something went wrong. Please try again.");
      }
    } finally {
      setPaying(false);
    }
  }

  function downloadPdf() {
    try {
      const invoice = undefined as unknown as { lineItems: unknown[] };
      void invoice.lineItems.length; // planted: the invoice was never loaded
    } catch (error) {
      console.error("Invoice export failed:", error);
    }
  }

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card text-card-foreground shadow-sm">
      <div className="flex items-center justify-between border-b border-border px-5 py-3">
        <p className="font-semibold">
          Northwind <span className="text-muted-foreground">Billing</span>
        </p>
        <nav
          aria-label="Northwind"
          className="flex gap-4 text-sm text-muted-foreground"
        >
          <span className="font-medium text-foreground">Invoices</span>
          <span>Customers</span>
          <span>Settings</span>
        </nav>
      </div>

      <div className="grid gap-6 p-5 lg:grid-cols-[1.2fr_1fr]">
        <section aria-labelledby="nw-invoices">
          <h2 id="nw-invoices" className="mb-3 font-medium">
            Invoices
          </h2>
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-medium">Invoice</th>
                  <th className="px-3 py-2 font-medium">Customer</th>
                  <th className="px-3 py-2 font-medium">Due</th>
                  <th className="px-3 py-2 text-right font-medium">Amount</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {INVOICES.map((inv) => (
                  <tr key={inv.id} className="border-t border-border">
                    <td className="px-3 py-2 font-mono text-xs">{inv.id}</td>
                    <td className="px-3 py-2">{inv.customer}</td>
                    <td className="px-3 py-2">{inv.due}</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {money(inv.amount)}
                    </td>
                    <td className="px-3 py-2">{inv.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section
          aria-labelledby="nw-open"
          className="rounded-lg border border-border p-4"
        >
          <h2 id="nw-open" className="font-medium">
            INV-1042 · Contoso Ltd
          </h2>
          <dl className="mt-3 space-y-1.5 text-sm">
            {LINES.map((line) => (
              <div key={line.item} className="flex justify-between gap-3">
                <dt className="text-muted-foreground">{line.item}</dt>
                <dd className="tabular-nums">{money(line.amount)}</dd>
              </div>
            ))}
            <div className="flex justify-between gap-3 border-t border-border pt-2 font-semibold">
              <dt>Total due</dt>
              {/* Planted: the lines add up to $195.00. */}
              <dd className="tabular-nums">{money(18500)}</dd>
            </div>
          </dl>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button onClick={() => void pay()} disabled={paying}>
              {paying ? "Paying…" : "Pay invoice"}
            </Button>
            <Button variant="outline" onClick={downloadPdf}>
              Download PDF
            </Button>
          </div>
          {notice && (
            <p role="alert" className="mt-3 text-sm text-destructive">
              {notice}
            </p>
          )}
        </section>
      </div>

      {/* Settings: the card fields are covered in the video and hidden in the replay. */}
      <form
        aria-labelledby="nw-settings"
        className="space-y-3 border-t border-border p-5"
        autoComplete="on"
        onSubmit={(e) => e.preventDefault()}
      >
        <h2 id="nw-settings" className="font-medium">
          Settings · Payment method
        </h2>
        <div className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr]">
          <label className="block space-y-1 text-sm">
            <span>Card number</span>
            <input
              name="cardnumber"
              autoComplete="cc-number"
              inputMode="numeric"
              className="w-full rounded-md border border-input bg-background p-2"
              defaultValue="4242 4242 4242 4242"
            />
          </label>
          <label className="block space-y-1 text-sm">
            <span>Expiry</span>
            <input
              name="exp"
              autoComplete="cc-exp"
              className="w-full rounded-md border border-input bg-background p-2"
              defaultValue="12/34"
            />
          </label>
          <label className="block space-y-1 text-sm">
            <span>CVC</span>
            <input
              name="cvc"
              autoComplete="cc-csc"
              className="w-full rounded-md border border-input bg-background p-2"
              defaultValue="123"
            />
          </label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1 text-sm">
            <span>Promo code (shown: data-showbug-unmask)</span>
            <input
              name="promo"
              data-showbug-unmask
              className="w-full rounded-md border border-input bg-background p-2"
              defaultValue="WINTER10"
            />
          </label>
          <label className="block space-y-1 text-sm">
            <span>Account notes (hidden: data-private)</span>
            <input
              data-private
              className="w-full rounded-md border border-input bg-background p-2"
              defaultValue="secret customer note"
            />
          </label>
        </div>
        <p className="text-sm text-muted-foreground" data-showbug-mask>
          Billing address: 1 Demo Street, Springfield (hidden:
          data-showbug-mask)
        </p>
      </form>
    </div>
  );
}
