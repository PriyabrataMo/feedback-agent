# @showbug/react

React component for the Showbug bug-report widget. It loads the same script as the
plain `<script>` tag and keeps the signed-in user in sync.

Not published to npm yet. Until it is, copy `src/index.tsx` into your app, or use the
script tag (see `/docs/install` in the app, or `docs/integration.md`).

```tsx
import { Showbug } from "@showbug/react";

export function App() {
  return (
    <>
      {/* your app */}
      <Showbug
        projectKey="pk_your_project_key"
        apiUrl="https://api.showbugai.com"
        user={{ userId: "u_123", accountId: "acme", plan: "pro" }}
      />
    </>
  );
}
```

| Prop         | Required | Meaning                                                              |
| ------------ | -------- | -------------------------------------------------------------------- |
| `projectKey` | yes      | The project's public key from the dashboard.                         |
| `apiUrl`     | yes      | The Showbug API origin, as shown in the install snippet.             |
| `scriptUrl`  | no       | The loader script. Defaults to the production one; set it elsewhere.  |
| `user`       | no       | `{ userId, accountId, plan }`, all optional strings.                 |

Render it once. The widget lives outside the React tree for the life of the page:
unmounting the component does not remove the button, and a different `projectKey`
needs a page reload. It works in Next.js client and server trees (the file is marked
`"use client"`).

Build: `bun run build` (writes `dist/`).
