"use client";

import { Toaster as Sonner, type ToasterProps } from "sonner";
import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react";

/** Colours come from the page's own tokens, so the toast follows the theme without a provider. */
const Toaster = ({ ...props }: ToasterProps) => {
  return (
    <Sonner
      // Clicks go through everything but the toasts themselves (the gaps between them included).
      className="toaster group pointer-events-none"
      icons={{
        success: <CircleCheckIcon className="size-4" />,
        info: <InfoIcon className="size-4" />,
        warning: <TriangleAlertIcon className="size-4" />,
        error: <OctagonXIcon className="size-4" />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)",
        } as React.CSSProperties
      }
      toastOptions={{
        classNames: {
          toast: "cn-toast pointer-events-auto after:pointer-events-none",
        },
      }}
      {...props}
    />
  );
};

export { Toaster };
