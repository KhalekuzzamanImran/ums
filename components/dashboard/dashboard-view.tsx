"use client";

import { useQueries } from "@tanstack/react-query";
import { LayoutDashboard } from "lucide-react";
import { useMemo, type CSSProperties } from "react";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { Skeleton } from "@/components/ui/skeleton";
import { apiGet, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { resourceKey } from "@/lib/api/keys";
import { dashboardGroups } from "@/lib/api/schemas";
import { GROUP_LABELS, GROUPS, normalize, readingOrder, type DashboardModel } from "@/lib/dashboard";
import { useWorkspace } from "@/lib/workspace";
import { useNames } from "./use-names";
import { WidgetCard } from "./widget-card";

/**
 * All dashboards readable in the current scope, from every backend dashboard
 * group. A group whose route is disabled (404) contributes nothing; listings
 * contain only widgets whose every source the user can currently read.
 */
export function useDashboards() {
  const { scope, period } = useWorkspace();
  const ready = !!scope.tenant && !!scope.organization;
  const results = useQueries({
    queries: GROUPS.map((group) => {
      // Indicator listings are authorized against the evaluated period, so they need one.
      const query = group === "indicator-dashboards" ? { start: period.start, end: period.end } : undefined;
      return {
      queryKey: resourceKey(scope, `workspace/${group}/`, query),
      queryFn: async ({ signal }: { signal: AbortSignal }) => {
        try {
          return normalize(group, await apiGet(`workspace/${group}/`, dashboardGroups[group], { headers: scopeHeaders(scope), query, signal }));
        } catch (error) {
          if (error instanceof ApiError && error.notFound) return [] as DashboardModel[];
          throw error;
        }
      },
      enabled: ready, staleTime: 60_000,
    }; }),
  });
  const dashboards = useMemo(() => results.flatMap((result) => result.data ?? []), [results]);
  const errors = results.map((result) => result.error).filter(Boolean) as Error[];
  const forbidden = errors.find((error) => error instanceof ApiError && error.forbidden);
  return {
    dashboards, pending: ready && results.some((result) => result.isPending), errors, forbidden,
    refetch: () => results.forEach((result) => void result.refetch()),
  };
}

/** Distinct dashboard codes with their best label, in first-seen order. */
export function dashboardIndex(dashboards: DashboardModel[]) {
  const index = new Map<string, { code: string; label: string; groups: string[]; widgets: number }>();
  for (const dashboard of dashboards) {
    const entry = index.get(dashboard.code) ?? { code: dashboard.code, label: dashboard.label, groups: [], widgets: 0 };
    entry.groups.push(GROUP_LABELS[dashboard.group]);
    entry.widgets += dashboard.widgets.length;
    index.set(dashboard.code, entry);
  }
  return [...index.values()];
}

const ROW = 76;

export function DashboardGrid({ dashboard, names }: { dashboard: DashboardModel; names: (id: string) => string | undefined }) {
  return <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-12" style={{ gridAutoRows: ROW }}>
    {readingOrder(dashboard.widgets).map((widget) => <div key={widget.code}
      className="min-w-0 sm:[grid-column:span_var(--w-sm)] lg:[grid-column:var(--col)] lg:[grid-row:var(--row)] [grid-row:span_var(--h)]"
      style={{
        "--col": `${widget.x + 1} / span ${Math.min(widget.width, 12 - widget.x)}`,
        "--row": `${widget.y + 1} / span ${widget.height}`,
        "--h": Math.max(2, Math.min(widget.height, 5)),
        "--w-sm": widget.width > 6 ? 2 : 1,
      } as CSSProperties}>
      <WidgetCard widget={widget} names={names} />
    </div>)}
  </div>;
}

export function DashboardSections({ dashboards }: { dashboards: DashboardModel[] }) {
  const assets = useMemo(() => dashboards.flatMap((d) => d.widgets.flatMap((w) => w.assets ?? [])), [dashboards]);
  const names = useNames(assets);
  const withWidgets = dashboards.filter((dashboard) => dashboard.widgets.length > 0);
  if (!withWidgets.length) {
    return <EmptyState icon={LayoutDashboard} title="No readable widgets">
      This dashboard has no widgets whose data you can currently read in the selected scope.</EmptyState>;
  }
  return <div className="space-y-6">{withWidgets.map((dashboard) => <section key={`${dashboard.group}:${dashboard.code}`} aria-labelledby={`${dashboard.group}-${dashboard.code}`}>
    {withWidgets.length > 1 && <h2 id={`${dashboard.group}-${dashboard.code}`} className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
      {GROUP_LABELS[dashboard.group]}</h2>}
    <DashboardGrid dashboard={dashboard} names={names} />
  </section>)}</div>;
}

export function DashboardLoading() {
  return <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
    {Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className={i > 3 ? "h-56 lg:col-span-2" : "h-32"} />)}
  </div>;
}

export function DashboardErrors({ errors, onRetry }: { errors: Error[]; onRetry: () => void }) {
  return errors.length ? <ErrorState error={errors[0]} onRetry={onRetry} subject="these dashboards" /> : null;
}
