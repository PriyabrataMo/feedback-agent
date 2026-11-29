"use client";

import { useActionState, useState, useTransition } from "react";
import { Eye, EyeOff } from "lucide-react";
import { acceptInvite, createOrg, demoSignIn, devSignIn } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { clearQueries } from "@/lib/query/client";
import { FormError } from "./bits";
import { Field } from "./field";
import { useFocusError } from "./focus-error";
import { Form } from "./until-hydrated";
import { fresh } from "@/lib/stale-build";

// A page older than the deploy reloads instead of posting an action the server no longer has.
const devSignInFresh = fresh(devSignIn);
const demoSignInFresh = fresh(demoSignIn);
const createOrgFresh = fresh(createOrg);

export function DevSignIn({ next }: { next: string }) {
  const [state, action, pending] = useActionState(devSignInFresh, null);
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
  const [state, action, pending] = useActionState(demoSignInFresh, null);
  // Controlled so React's form reset after a failed sign-in keeps the email.
  const [email, setEmail] = useState("");
  const [show, setShow] = useState(false);
  const failed = state && !state.ok ? state : null;
  // A wrong email or password is said under the password; anything else (rate limit, API down) under the form.
  const credentials = failed?.code === "invalid_credentials";
  const form = useFocusError(failed);
  return (
    <Form
      ref={form}
      action={(form) => {
        clearQueries();
        action(form);
      }}
      className="space-y-3"
    >
      <input type="hidden" name="next" value={next} />
      <Field id="demo-email" label="Email">
        {(control) => (
          <Input
            {...control}
            name="email"
            type="email"
            required
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        )}
      </Field>
      <Field
        id="demo-password"
        label="Password"
        error={credentials ? failed.error : null}
      >
        {(control) => (
          <div className="relative">
            <Input
              {...control}
              name="password"
              type={show ? "text" : "password"}
              required
              autoComplete="current-password"
              className="pr-10"
            />
            <button
              type="button"
              aria-label={show ? "Hide password" : "Show password"}
              aria-pressed={show}
              onClick={() => setShow(!show)}
              className="absolute inset-y-0 right-0 grid w-10 place-items-center rounded-r-lg text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            >
              {show ? (
                <EyeOff aria-hidden="true" className="size-4" />
              ) : (
                <Eye aria-hidden="true" className="size-4" />
              )}
            </button>
          </div>
        )}
      </Field>
      <FormError message={credentials ? null : failed?.error} />
      <Button type="submit" className="h-10 w-full" disabled={pending}>
        {pending ? "Signing in…" : "Sign in"}
      </Button>
    </Form>
  );
}

export function CreateOrgForm() {
  const [state, action, pending] = useActionState(createOrgFresh, null);
  // Controlled so React's form reset after a refused name keeps what was typed.
  const [name, setName] = useState("");
  const failed = state && !state.ok ? state : null;
  const nameTaken = failed?.code === "slug_taken" || failed?.code === "invalid";
  return (
    <Form
      action={(form) => {
        // The list of organisations the browser remembers is about to be out of date.
        clearQueries();
        action(form);
      }}
      className="space-y-4"
    >
      <Field
        id="org-name"
        label="Organisation name"
        error={nameTaken ? failed.error : null}
        hint="Usually your company. You can rename it later and invite your team next."
      >
        {(control) => (
          <Input
            {...control}
            name="name"
            required
            minLength={2}
            maxLength={80}
            autoFocus
            placeholder="Acme Inc."
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        )}
      </Field>
      <FormError message={nameTaken ? null : failed?.error} />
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
            const result = await fresh(acceptInvite)(token);
            if (result && !result.ok) setError(result.error);
          })
        }
      >
        {pending ? "Joining…" : "Accept invite"}
      </Button>
    </div>
  );
}
