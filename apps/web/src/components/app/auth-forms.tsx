"use client";

import { useActionState, useState, useTransition } from "react";
import { acceptInvite, createOrg, demoSignIn, devSignIn } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { clearQueries } from "@/lib/query/client";
import { FormError } from "./bits";
import { Form } from "./until-hydrated";

export function DevSignIn({ next }: { next: string }) {
  const [state, action, pending] = useActionState(devSignIn, null);
  return (
    <Form
      action={(form) => {
        clearQueries();
        action(form);
      }}
      className="space-y-3"
    >
      <input type="hidden" name="next" value={next} />
      <div className="space-y-1.5">
        <Label htmlFor="dev-email">Email</Label>
        <Input
          id="dev-email"
          name="email"
          type="email"
          required
          autoComplete="email"
          placeholder="you@example.com"
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="dev-name">Name (optional)</Label>
        <Input id="dev-name" name="name" autoComplete="name" />
      </div>
      <FormError message={state && !state.ok ? state.error : null} />
      <Button
        type="submit"
        variant="outline"
        className="h-10 w-full"
        disabled={pending}
      >
        {pending ? "Signing in…" : "Continue with a dev account"}
      </Button>
    </Form>
  );
}

export function DemoSignIn({ next }: { next: string }) {
  const [state, action, pending] = useActionState(demoSignIn, null);
  // Controlled so React's form reset after a failed sign-in keeps the email.
  const [email, setEmail] = useState("");
  return (
    <Form
      action={(form) => {
        clearQueries();
        action(form);
      }}
      className="space-y-3"
    >
      <input type="hidden" name="next" value={next} />
      <div className="space-y-1.5">
        <Label htmlFor="demo-email">Email</Label>
        <Input
          id="demo-email"
          name="email"
          type="email"
          required
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="demo-password">Password</Label>
        <Input
          id="demo-password"
          name="password"
          type="password"
          required
          autoComplete="current-password"
        />
      </div>
      <FormError message={state && !state.ok ? state.error : null} />
      <Button type="submit" className="h-10 w-full" disabled={pending}>
        {pending ? "Signing in…" : "Sign in"}
      </Button>
    </Form>
  );
}

export function CreateOrgForm() {
  const [state, action, pending] = useActionState(createOrg, null);
  return (
    <Form
      action={(form) => {
        // The list of organisations the browser remembers is about to be out of date.
        clearQueries();
        action(form);
      }}
      className="space-y-4"
    >
      <div className="space-y-1.5">
        <Label htmlFor="org-name">Organisation name</Label>
        <Input
          id="org-name"
          name="name"
          required
          minLength={2}
          maxLength={80}
          autoFocus
          placeholder="Acme Inc."
          aria-describedby="org-name-hint"
        />
        <p id="org-name-hint" className="text-sm text-muted-foreground">
          Usually your company. You can rename it later and invite your team
          next.
        </p>
      </div>
      <FormError message={state && !state.ok ? state.error : null} />
      <Button type="submit" className="h-10 w-full" disabled={pending}>
        {pending ? "Creating…" : "Create organisation"}
      </Button>
    </Form>
  );
}

export function AcceptInvite({ token }: { token: string }) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="space-y-3">
      <FormError message={error} />
      <Button
        className="h-10 w-full"
        disabled={pending}
        onClick={() =>
          start(async () => {
            clearQueries();
            const result = await acceptInvite(token);
            if (result && !result.ok) setError(result.error);
          })
        }
      >
        {pending ? "Joining…" : "Accept invite"}
      </Button>
    </div>
  );
}
