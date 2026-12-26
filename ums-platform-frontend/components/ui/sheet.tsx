"use client";
import { X } from "lucide-react";
import { Dialog as D } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/utils";

export const Sheet = D.Root;
export const SheetTrigger = D.Trigger;
export const SheetClose = D.Close;

/** Side drawer (detail panels, configuration, mobile navigation). */
export function SheetContent({ side = "right", title, description, children, className, ...props }:
  ComponentProps<typeof D.Content> & { side?: "left" | "right"; title: ReactNode; description?: ReactNode; hideTitle?: boolean }) {
  return <D.Portal>
    <D.Overlay className="fixed inset-0 z-40 bg-overlay data-[state=open]:animate-in" />
    <D.Content className={cn("fixed inset-y-0 z-50 flex w-full flex-col border-border bg-surface shadow-pop focus:outline-none",
      side === "right" ? "right-0 border-l sm:max-w-md" : "left-0 border-r sm:max-w-xs", className)} {...props}>
      <div className="flex items-start justify-between gap-4 border-b border-border px-5 py-4">
        <div className="min-w-0">
          <D.Title className="truncate text-base font-semibold">{title}</D.Title>
          {description ? <D.Description className="mt-0.5 text-xs text-muted-foreground">{description}</D.Description>
            : <D.Description className="sr-only">Panel</D.Description>}
        </div>
        <D.Close className="rounded-md p-1 text-muted-foreground hover:bg-surface-muted" aria-label="Close panel"><X className="size-4" /></D.Close>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto scrollbar-thin">{children}</div>
    </D.Content>
  </D.Portal>;
}

export function Dialog({ open, onOpenChange, title, description, children, footer }:
  { open: boolean; onOpenChange: (open: boolean) => void; title: ReactNode; description?: ReactNode; children?: ReactNode; footer?: ReactNode }) {
  return <D.Root open={open} onOpenChange={onOpenChange}>
    <D.Portal>
      <D.Overlay className="fixed inset-0 z-40 bg-overlay" />
      <D.Content className="fixed left-1/2 top-1/2 z-50 w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border bg-surface p-5 shadow-pop focus:outline-none">
        <D.Title className="text-base font-semibold">{title}</D.Title>
        {description ? <D.Description className="mt-1 text-sm text-muted-foreground">{description}</D.Description>
          : <D.Description className="sr-only">Dialog</D.Description>}
        {children && <div className="mt-4">{children}</div>}
        {footer && <div className="mt-5 flex justify-end gap-2">{footer}</div>}
      </D.Content>
    </D.Portal>
  </D.Root>;
}
