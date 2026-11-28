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

- Every form value is masked in the page replay. Network capture keeps method, URL without query, status
  and timing; never headers or bodies. URLs lose their query strings.
- `data-private` on an element leaves it out of the replay and the click log.
- Being added by the privacy work (see `/docs/privacy`): `data-showbug-mask`, `data-showbug-block`
  (alias of `data-private`), `data-showbug-unmask`, card-number redaction and video covering.
- The tab video is a real screen recording. Until video covering ships, do not load the widget on pages
  that show data that must never be recorded.

## Content Security Policy

```
script-src   <loader origin>
connect-src  <API origin> https://api.openai.com https://*.s3.ap-south-1.amazonaws.com
style-src    'unsafe-inline'
```

`Permissions-Policy` must not deny `display-capture` or `microphone`.

## Limits

Per project, set in the dashboard: longest report 180 s (30 to 600), 30 reports per hour (0 to 300), 1,000
per 30 days (0 to 10,000). The per-IP limit (default 10 per hour) is saved but not enforced yet. Pausing the
project or revoking a key stops new reports within 30 seconds.

## Troubleshooting

- No button: check the console for `[showbug]` messages (missing `data-key`, or no HTTPS / screen capture).
- CORS error on `/api/v1/sessions`: the page's origin is not allowed, the key is wrong or revoked, or
  `data-api` is wrong.
- "Reporting is turned off on this site right now.": the project is paused or the key revoked.
- "Too many reports right now.": the hourly or monthly limit was reached.
