# Add Showbug to your site

The same guide is served at `/docs` (`apps/web/src/app/docs/page.tsx`). Keep the two in step.

Showbug adds a "Report a problem" button to your product. When someone clicks it they share their tab,
talk through the problem with a voice agent, and you get the recording, the transcript and what the page
was doing.

## 1. Quick start

1. Sign in at `/login` with Google and create an organisation.
2. Create a project. Add every origin the widget will run on (`https://app.example.com`; add
   `http://localhost:3000` to test locally). A key only works from origins on this list. An origin is
   scheme, host and port, with no path.
3. Copy the snippet from the project page (your key is filled in) and paste it before `</body>` on every
   page where people should be able to report a problem:

```html
<script
  src="https://showbugai.com/sdk/loader.js"
  data-key="pk_live_your_key"
  data-api="https://api.showbugai.com"
  async
></script>
```

Reload. The button appears bottom-right. Record a test report; it shows under **Sessions** when you end it.

| Attribute | Meaning |
|---|---|
| `src` | the loader, about 9 KB. It records nothing; the recorder downloads only after a click |
| `data-key` | the project's public key. Safe to publish |
| `data-api` | where reports are sent. Defaults to the origin of `src` |

## 2. Next.js

```tsx
// app/layout.tsx
import Script from "next/script";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        {children}
        <Script
          src="https://showbugai.com/sdk/loader.js"
          data-key="pk_live_your_key"
          data-api="https://api.showbugai.com"
          strategy="afterInteractive"
        />
      </body>
    </html>
  );
}
```

## 3. React

`packages/react` holds `@showbug/react`. It is not on npm yet, so copy `packages/react/src/index.tsx`
into your app (it has no dependencies besides React), then:

```tsx
<Showbug
  projectKey="pk_live_your_key"
  apiUrl="https://api.showbugai.com"
  user={{ userId: "u_123", accountId: "acme", plan: "pro" }}
/>
```

Render it once near the root. The widget lives outside the React tree in its own shadow root: your
styles do not reach it, it survives client-side navigation, and unmounting the component does not remove
it.

## 4. Identify your users

```js
window.Showbug?.identify({
  userId: "u_123", // your id for the person
  accountId: "acme", // the customer account they belong to
  plan: "pro",
});
```

Call it after the script has loaded and again when the user changes. All fields are optional strings,
cut at 200 characters. Send ids rather than names or email addresses unless you want those stored.

## 5. Hide sensitive content

Add `data-private` to any element that must not appear in the page replay. Password fields are always
left out.

**The tab video is a real screen recording. `data-private` does not blur it.** If a page shows data
that must never be recorded, do not load the widget there.

Network diagnostics keep the method, the address without its query string, the status and the timing.
Headers and bodies are never collected.

## 6. What your users need

- Chrome on a desktop computer.
- A page on HTTPS (or `localhost`).
- To allow tab sharing and the microphone when the browser asks.

## 7. Content Security Policy

Only if your site sends one:

```
script-src   https://showbugai.com
connect-src  https://api.showbugai.com https://api.openai.com
style-src    'unsafe-inline'
```

- `connect-src` also needs the storage bucket host when recordings go to S3.
- `Permissions-Policy` must not deny `display-capture` or `microphone`.
- Trusted Types enforcement is not supported.

This list is derived from the code and has not been tested against real policies. Ship it as
`Content-Security-Policy-Report-Only` first.

## 8. Limits and pausing

Per project, editable in its settings (platform range in brackets):

| Limit | Default |
|---|---|
| Longest recording | 180 s (30–600) |
| Reports per hour | 30 (0–300) |
| Reports per month | 1000 (0–10000) |
| Reports per visitor address per hour | 10 (0–60) |

Pausing a project stops new reports without touching your site. Revoking a key takes up to 30 seconds.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| No button | Console says "missing data-key": the tag has no `data-key`. Script blocked: add the `script-src` entry |
| Button, but a report will not start | The page's exact origin is in the project's allowed origins; the key is active; the project is not paused |
| "Try again later" | A project limit was reached |
| Nothing under Sessions | The report must be ended; check you are looking at the right organisation |
