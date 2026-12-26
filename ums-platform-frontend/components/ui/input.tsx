import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(
    "h-9 w-full min-w-0 rounded-md border border-border bg-surface px-3 text-sm text-foreground placeholder:text-subtle-foreground",
    "focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:opacity-50 aria-invalid:border-critical",
    className)} {...props} />;
}

export function Label({ className, ...props }: ComponentProps<"label">) {
  return <label className={cn("text-xs font-medium text-foreground", className)} {...props} />;
}

export function FieldError({ children, id }: { children?: string; id?: string }) {
  return children ? <p id={id} role="alert" className="text-xs text-critical">{children}</p> : null;
}

export function NativeSelect({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(
    "h-9 w-full rounded-md border border-border bg-surface px-2.5 text-sm text-foreground focus-visible:outline-2 focus-visible:outline-ring",
    className)} {...props} />;
}
