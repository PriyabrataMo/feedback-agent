# Add Showbug to your site

Short form of the in-app docs at `/docs` (`apps/web/src/app/docs/`). The docs site is the full reference; keep
the two consistent.

## Quick start

1. Sign in at `/login` and create an organisation.
2. Create a project and list every origin the widget runs on, one per line (`https://app.example.com`, plus
   `http://localhost:3000` to test locally). Scheme, host and port must match exactly; no paths, no wildcards.
3. Copy the snippet from the project page (key and API address filled in) and paste it before `</body>`:

```html
<script
  src="https://showbugai.com/sdk/loader.js"
  data-key="pk_your_project_key"
  data-api="https://api.showbugai.com"
  async
></script>
```

4. Reload, click **Report a problem**, share this tab and the microphone, talk, click Done. The report is
   under **Sessions**.

| Attribute | Required | Default | Meaning |
|---|---|---|---|
| `data-key` | yes | none | The project's public key. Not a secret; only works from allowed origins. |
| `data-api` | no | the script's origin | Where reports are sent. Use the value from the project page. |

The loader is about 5 KB compressed. The recorder (about 90 KB compressed) downloads only after Start.

## React and Next.js

- React: copy the `Showbug` component from the project page (or `/docs/install`) and render it once near the
  root. `@showbug/react` (`packages/react`) is the same component; it is not on npm yet.
- Next.js App Router: load the script from `app/layout.tsx` with `next/script` and
  `strategy="afterInteractive"`.

## Identify users

```js
window.Showbug?.identify({ userId: "u_123", accountId: "acme", plan: "pro" }); // all optional, 200 chars each
```

## Privacy

All masking runs in the visitor's browser, before anything is uploaded. The server removes card numbers from
transcripts, console messages and click text and strips query strings from addresses a second time, but it
cannot mask replay events or video. The full list and examples are at `/docs/privacy`.

- **Page replay:** every form field's value is starred, and password, card, one-time-code and hidden fields
  become `********`. Text in `contenteditable` editors is masked like a field. Luhn-valid card numbers become
  `[REDACTED]`. The content of `<meta>` tags named csrf, xsrf, token, nonce or secret is dropped. Other page
  text and attributes (link addresses with their query strings, `data-*`, image and stylesheet URLs) are
  recorded as they are.
- **Tab video:** the widget paints solid boxes over every text-like field and editor (a one-time code, PIN,
  API key or "show password" box included), over card numbers written in page text, over fields inside open
  shadow roots and same-origin iframes, and over each cross-origin or sandboxed iframe. Checkboxes, radio
  buttons and buttons stay visible, and so does everything else on screen: page text, images, anything
  inside a closed shadow root.
- **Audio** is recorded as spoken. The agent tells people not to read out secrets, but card numbers are
  removed from the transcript only, not from the audio.
- **Attributes you add:** `data-showbug-mask` (text hidden, element covered in the video),
  `data-showbug-block` (replaced by a box, covered in the video; `data-private` is the older name),
  `data-showbug-unmask` (a field, editor or iframe shown as typed; card numbers are still hidden, and
  password, card, one-time-code and hidden fields stay hidden). Clicks inside a masked, blocked or editor
  element are not logged.
- **`data-mask-all-text`** on the loader `<script>` tag hides all page text: starred in the replay, boxed in
  the video. It has no opt-out. Text drawn in images or canvas still shows.
- Network capture keeps method, URL without query, status and timing; never headers or bodies. URLs lose
  their query strings.

## Content Security Policy

```
script-src   <loader origin>
connect-src  <API origin> https://*.s3.ap-south-1.amazonaws.com
style-src    'unsafe-inline'
```

The widget no longer calls the voice provider's API from the page: its WebRTC offer goes to the API origin, which
opens the call. Sites that already allow `https://api.openai.com` can keep or drop it.

`Permissions-Policy` must not deny `display-capture` or `microphone`.

## Limits

Per project, set in the dashboard: longest report 180 s (30 to 600), 30 reports per hour (0 to 300), 1,000
per 30 days (0 to 10,000), and 10 per visitor address per hour (0 to 60). Above the projects, an organisation may
start 200 reports in 24 hours and the platform 500. Pausing the project or revoking a key stops new reports
within 30 seconds.

## Troubleshooting

- No button: check the console for `[showbug]` messages (missing `data-key`, or no HTTPS / screen capture).
- CORS error on `/api/v1/sessions`: the page's origin is not allowed, the key is wrong or revoked, or
  `data-api` is wrong.
- "Reporting is turned off on this site right now.": the project is paused or the key revoked.
- "Too many reports right now.": the hourly or monthly limit was reached.
