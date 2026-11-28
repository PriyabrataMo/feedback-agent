import Script from "next/script";
import { connection } from "next/server";
import { Suspense } from "react";
import { publicApiUrl } from "@/lib/server/data";
import { DemoActions } from "./demo-actions";

export const metadata = {
  title: "Acme Billing (Showbug demo host app)",
  robots: { index: false, follow: false, noarchive: true },
};

/** A stand-in "customer SaaS" that embeds the SDK exactly as a real customer would. */
export default function DemoPage() {
  return (
    <main className="mx-auto max-w-3xl space-y-6 p-10">
      <h1 className="text-2xl font-semibold">Acme Billing</h1>
      <p className="text-muted-foreground">
        Pretend this is a customer&apos;s product with Showbug embedded. Break
        something, then click &ldquo;Report a problem&rdquo; (bottom right) and
        describe it out loud.
      </p>
      <DemoActions />
      {/* Test checkout: these fields are hidden in the video and the replay. */}
      <form className="space-y-3 rounded border p-4" autoComplete="on">
        <h2 className="font-medium">Checkout</h2>
        <label className="block space-y-1 text-sm">
          <span>Card number</span>
          <input
            name="cardnumber"
            autoComplete="cc-number"
            inputMode="numeric"
            className="w-full rounded border p-2"
            defaultValue="4242 4242 4242 4242"
          />
        </label>
        <div className="flex gap-3">
          <label className="block flex-1 space-y-1 text-sm">
            <span>Expiry</span>
            <input
              name="exp"
              autoComplete="cc-exp"
              className="w-full rounded border p-2"
              defaultValue="12/34"
            />
          </label>
          <label className="block flex-1 space-y-1 text-sm">
            <span>CVC</span>
            <input
              name="cvc"
              autoComplete="cc-csc"
              className="w-full rounded border p-2"
              defaultValue="123"
            />
          </label>
        </div>
        <label className="block space-y-1 text-sm">
          <span>Promo code (shown: data-showbug-unmask)</span>
          <input
            name="promo"
            data-showbug-unmask
            className="w-full rounded border p-2"
            defaultValue="WINTER10"
          />
        </label>
        <p className="text-sm" data-showbug-mask>
          Billing address: 1 Demo Street, Springfield
        </p>
        <p className="text-sm">Card on file: 4242 4242 4242 4242</p>
      </form>
      <label className="block space-y-1 text-sm">
        <span>Account notes (explicitly private)</span>
        <input
          data-private
          className="w-full rounded border p-2"
          defaultValue="secret customer note"
        />
      </label>
      <Suspense>
        <Widget />
      </Suspense>
    </main>
  );
}

/** The key is a per-environment setting (DEMO_PUBLIC_KEY); src/proxy.ts answers 404 when production has none. */
async function Widget() {
  await connection();
  return (
    <Script
      src="/sdk/loader.js"
      data-key={process.env.DEMO_PUBLIC_KEY || "pk_dev_demo"}
      data-api={publicApiUrl()}
      strategy="afterInteractive"
    />
  );
}
