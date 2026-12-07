"use client";
import { Popover as P } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export const Popover = P.Root;
export const PopoverTrigger = P.Trigger;
export const PopoverClose = P.Close;
export function PopoverContent({ className, align = "start", ...props }: ComponentProps<typeof P.Content>) {
  return <P.Portal><P.Content align={align} sideOffset={6} className={cn(
    "z-50 rounded-lg border border-border bg-surface-raised shadow-pop focus:outline-none", className)} {...props} /></P.Portal>;
}
