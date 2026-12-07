import { AlertTriangle, Ban, Inbox, Lock, RefreshCw, ServerCrash, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { ApiError } from "@/lib/api/errors";
import { cn } from "@/lib/utils";
import { Button } from "./button";

export function StateMessage({ icon: Icon = Inbox, title, children, action, tone = "neutral", compact, className }:
  { icon?: LucideIcon; title: string; children?: ReactNode; action?: ReactNode; tone?: "neutral" | "warning" | "critical";
    compact?: boolean; className?: string }) {
  return <div role={tone === "neutral" ? "status" : "alert"} className={cn("flex flex-col items-center justify-center text-center",
    compact ? "gap-1.5 py-4" : "gap-2 py-10", className)}>
    <span className={cn("flex items-center justify-center rounded-full", compact ? "size-8" : "size-10",
      tone === "critical" ? "bg-critical-soft text-critical" : tone === "warning" ? "bg-warning-soft text-warning" : "bg-surface-muted text-muted-foreground")}>
      <Icon className={compact ? "size-4" : "size-5"} />
    </span>
    <p className={cn("font-medium text-foreground", compact ? "text-xs" : "text-sm")}>{title}</p>
    {children && <div className={cn("max-w-sm text-muted-foreground", compact ? "text-[11px]" : "text-xs")}>{children}</div>}
    {action}
  </div>;
}

export const EmptyState = (props: Parameters<typeof StateMessage>[0]) => <StateMessage icon={Inbox} {...props} />;

/** Maps a failed read to the right state: access denied, unavailable, or a retryable error. */
export function ErrorState({ error, onRetry, compact, subject = "this information" }:
  { error: unknown; onRetry?: () => void; compact?: boolean; subject?: string }) {
  const api = error instanceof ApiError ? error : null;
  if (api?.forbidden) return <StateMessage compact={compact} icon={Lock} tone="warning" title="Access denied">
    You are not authorized to view {subject} in this workspace.</StateMessage>;
  if (api?.notFound) return <StateMessage compact={compact} icon={Ban} title="Not available">
    {subject.charAt(0).toUpperCase() + subject.slice(1)} is not enabled or not readable in the selected workspace.</StateMessage>;
  const retry = onRetry && <Button size="sm" variant="outline" onClick={onRetry}><RefreshCw />Retry</Button>;
  if (api?.retryable) return <StateMessage compact={compact} icon={ServerCrash} tone="warning" title="Temporarily unavailable" action={retry}>
    {api.message}</StateMessage>;
  return <StateMessage compact={compact} icon={AlertTriangle} tone="critical" title="Could not load data" action={retry}>
    {api?.message ?? "An unexpected error occurred."}{api?.requestId && <span className="block font-mono">Request {api.requestId}</span>}
  </StateMessage>;
}
