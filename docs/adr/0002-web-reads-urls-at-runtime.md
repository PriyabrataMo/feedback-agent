# The web app reads its API and site URLs at runtime

The web image must run unchanged in dev, preprod and prod (ADR 0001), so it no longer bakes `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_SITE_URL` in at build time: the web server reads them from its environment file and hands them to the browser. Do not reintroduce a `NEXT_PUBLIC_*` value that differs per environment; it would silently tie a build to one environment and break promotion. Values that are the same everywhere, such as the build number, may still be baked in.

## Considered Options

- **Serve the API on the web's origin** (Caddy routes `/api/*`), so the browser uses relative URLs. Rejected for now: it changes CORS, cookies and how the SDK widget finds its origin.
- **One web image per environment per build.** Rejected: prod would not run the bytes that passed preprod.
