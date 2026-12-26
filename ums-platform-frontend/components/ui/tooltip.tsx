"use client";
import { Tooltip as T } from "radix-ui";
import type { ReactNode } from "react";

export const TooltipProvider = T.Provider;

export function Tooltip({ content, children, side = "right", disabled }:
  { content: ReactNode; children: ReactNode; side?: "top" | "right" | "bottom" | "left"; disabled?: boolean }) {
  if (disabled) return <>{children}</>;
  return <T.Root delayDuration={250}>
    <T.Trigger asChild>{children}</T.Trigger>
    <T.Portal>
      <T.Content side={side} sideOffset={8}
        className="z-50 rounded-md bg-nav px-2 py-1 text-xs font-medium text-nav-foreground shadow-pop">
        {content}
      </T.Content>
    </T.Portal>
  </T.Root>;
}
