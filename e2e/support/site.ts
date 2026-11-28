import http from "node:http";
import type { AddressInfo } from "node:net";
import { API_URL, BASE_URL } from "./env";

export const CARD = "4242 4242 4242 4242";

/**
 * A customer's page with the Showbug snippet on it, served from this machine: its own origin, as a real
 * customer's would be, so the project's allowed origins and CORS are exercised. The button breaks the way
 * a real checkout does (a console error, a failing request), and the card field must never reach the replay.
 * Set `key` once the project exists: the project needs this page's origin, which needs the port.
 */
export async function customerSite() {
  const site = { key: "", origin: "", close: () => Promise.resolve() };
  const server = http.createServer((request, response) => {
    if (request.url?.startsWith("/api/pay")) {
      response.writeHead(500).end("boom");
      return;
    }
    response.writeHead(200, { "content-type": "text/html" })
      .end(`<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Acme checkout</title></head>
<body>
  <h1>Acme checkout</h1>
  <label>Card number <input name="cardnumber" autocomplete="cc-number" value="${CARD}"></label>
  <button id="pay" type="button">Pay now</button>
  <script>
    document.getElementById("pay").addEventListener("click", () => {
      console.error("TypeError: total is undefined");
      fetch("/api/pay", { method: "POST" });
    });
  </script>
  <script src="${BASE_URL}/sdk/loader.js" data-key="${site.key}" data-api="${API_URL}" async></script>
</body>
</html>`);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  site.origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  site.close = () =>
    new Promise<void>((resolve) => server.close(() => resolve()));
  return site;
}
