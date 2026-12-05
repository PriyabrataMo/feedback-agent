"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui/button";

export function CopyButton({
  value,
  label = "Copy",
  iconOnly = false,
  className,
}: {
  /** A function is read when clicked: for what only the browser knows (the address of this page). */
  value: string | (() => string);
  label?: string;
  /** Just the icon, with `label` as its name: for a place too tight for a word. */
  iconOnly?: boolean;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(
        typeof value === "function" ? value() : value,
      );
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard blocked (insecure origin or denied permission): the text stays selectable.
    }
  }
  return (
    <Button
      type="button"
      variant="outline"
      size={iconOnly ? "icon-sm" : "sm"}
      onClick={copy}
      className={className}
      aria-label={copied ? "Copied" : label}
      title={iconOnly ? label : undefined}
    >
      {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      {!iconOnly && (copied ? "Copied" : label)}
      {iconOnly && copied && (
        <span role="status" className="sr-only">
          Copied
        </span>
      )}
    </Button>
  );
}

export function CodeBlock({
  code,
  className,
}: {
  code: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "relative rounded-card border border-border bg-muted/60",
        className,
      )}
    >
      <CopyButton value={code} className="absolute top-2 right-2 bg-card" />
      <pre className="sb-code overflow-x-auto p-4 pr-24">
        <code>{code}</code>
      </pre>
    </div>
  );
}
