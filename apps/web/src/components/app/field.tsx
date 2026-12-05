import { cn } from "@/lib/cn";
import { Label } from "@/components/ui/label";

type Control = {
  id: string;
  "aria-invalid"?: true;
  "aria-describedby"?: string;
};

/**
 * A labelled control with its help and its error. The error replaces the help, sits under the control and is
 * announced; the control is marked invalid and points at whichever one is showing.
 */
export function Field({
  id,
  label,
  hint,
  error,
  className,
  children,
}: {
  id: string;
  label: React.ReactNode;
  hint?: React.ReactNode;
  error?: string | null;
  className?: string;
  children: (control: Control) => React.ReactNode;
}) {
  return (
    <div className={cn("max-w-full space-y-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      {children({
        id,
        "aria-invalid": error ? true : undefined,
        "aria-describedby": error
          ? `${id}-error`
          : hint
            ? `${id}-hint`
            : undefined,
      })}
      {error ? (
        <p
          id={`${id}-error`}
          role="alert"
          className="text-caption font-medium text-destructive"
        >
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="text-caption text-muted-foreground">
          {hint}
        </p>
      ) : null}
    </div>
  );
}
