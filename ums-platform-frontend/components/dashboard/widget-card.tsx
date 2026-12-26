"use client";

import { MoreHorizontal, RefreshCw, TriangleAlert } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { Tooltip } from "@/components/ui/tooltip";
import { LATEST_KINDS, refreshInterval, widgetRequest, type WidgetModel } from "@/lib/dashboard";
import { RANGE_PRESETS } from "@/lib/range";
import { formatTime, humanize } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";
import { renderPayload, rendererFor, type RenderContext } from "./renderers";

export function WidgetFrame({ title, subtitle, actions, children, className, status }:
  { title: string; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; status?: ReactNode }) {
  return <section aria-label={title} className={cn("flex h-full min-h-0 flex-col rounded-lg border border-border bg-surface shadow-card", className)}>
    <header className="flex items-start gap-2 px-3.5 pt-3">
      <div className="min-w-0 flex-1">
        <h3 className="truncate text-[13px] font-semibold leading-5">{title}</h3>
        {subtitle && <p className="truncate text-[11px] text-muted-foreground">{subtitle}</p>}
      </div>
      {status}
      {actions}
    </header>
    <div className="min-h-0 flex-1 px-3.5 pb-3 pt-2">{children}</div>
  </section>;
}

/** Shows the time of the last successful update, never a synthetic "live" tick. */
function Freshness({ updatedAt, fetching, failed }: { updatedAt: number; fetching: boolean; failed: boolean }) {
  const [, rerender] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => rerender((n) => n + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  if (!updatedAt) return null;
  return <Tooltip side="top" content={failed ? "The last refresh failed; showing the previous successful result." : `Last successful update ${formatTime(updatedAt)}`}>
    <span className={cn("flex items-center gap-1 text-[10px] tabular", failed ? "text-warning" : "text-subtle-foreground")}>
      {failed ? <TriangleAlert className="size-3" /> : <RefreshCw className={cn("size-3", fetching && "animate-spin")} />}
      {formatTime(updatedAt).slice(0, 5)}
    </span>
  </Tooltip>;
}

export function WidgetCard({ widget, names }: { widget: WidgetModel; names: RenderContext["names"] }) {
  const { period, range } = useWorkspace();
  const supported = rendererFor(widget) !== null;
  const request = widgetRequest(widget, period);
  const query = useScopedQuery(supported ? request.path : null, z.unknown(), {
    query: request.query, refetchInterval: refreshInterval(widget), staleTime: Math.min(refreshInterval(widget), 60_000),
  });
  const rangeLabel = RANGE_PRESETS.find((preset) => preset.value === range)?.label;
  const subtitle = request.query && "start" in request.query ? rangeLabel
    : widget.group === "dashboards" && LATEST_KINDS.has(widget.kind) ? "Latest reading"
    : widget.group === "dashboards" ? "Recent readings" : "Evaluated now";

  const actions = <DropdownMenu>
    <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" className="-mr-1.5 -mt-1 size-7" aria-label={`${widget.label} options`}><MoreHorizontal /></Button></DropdownMenuTrigger>
    <DropdownMenuContent>
      <DropdownMenuLabel>{humanize(widget.kind)} · {widget.group.replace(/-/g, " ")}</DropdownMenuLabel>
      <DropdownMenuItem onSelect={() => void query.refetch()} disabled={!supported}><RefreshCw />Refresh now</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>;

  return <WidgetFrame title={widget.label} subtitle={subtitle} actions={actions}
    status={<Freshness updatedAt={query.dataUpdatedAt} fetching={query.isFetching && !query.isPending} failed={query.isRefetchError} />}>
    {!supported ? <p className="text-xs text-muted-foreground">This widget type ({widget.kind}) is not supported by this version of the application.</p>
      : query.isPending ? <div className="flex h-full flex-col gap-2"><Skeleton className="h-7 w-1/2" /><Skeleton className="min-h-8 flex-1" /></div>
      : query.isError && !query.data ? <ErrorState compact error={query.error} onRetry={() => query.refetch()} subject="this widget" />
      : renderPayload(widget, query.data, names)}
  </WidgetFrame>;
}
