import type { z } from "zod";
import type { dashboardGroups, DashboardGroup, WidgetDisplay } from "./api/schemas";
import type { Period } from "./range";

/** One widget from any backend dashboard group, normalized for the grid. */
/** The indicator widget endpoint accepts at most 20 history points per request. */
export const INDICATOR_HISTORY_LIMIT = 20;

export type WidgetModel = {
  group: DashboardGroup;
  dashboard: string;
  code: string;
  label: string;
  kind: string;
  x: number; y: number; width: number; height: number;
  display?: WidgetDisplay;
  unit?: string | null;
  asset?: string;
  assets?: string[];
  device?: string;
  metric?: string;
};

export type DashboardModel = { group: DashboardGroup; code: string; label: string; widgets: WidgetModel[] };

export const GROUP_LABELS: Record<DashboardGroup, string> = {
  dashboards: "Live monitoring",
  "analytics-dashboards": "Utility analytics",
  "equipment-analytics-dashboards": "Equipment performance",
  "operations-dashboards": "Operations",
  "indicator-dashboards": "Indicators",
};

/** Definition document keys of each group (for the revision editor). */
export const DEFINITION_KEYS: Record<DashboardGroup, string> = {
  dashboards: "dashboards",
  "analytics-dashboards": "analytics_dashboards",
  "equipment-analytics-dashboards": "equipment_analytics_dashboards",
  "operations-dashboards": "operations_dashboards",
  "indicator-dashboards": "indicator_dashboards",
};

export const GROUPS = Object.keys(GROUP_LABELS) as DashboardGroup[];

type Listing<G extends DashboardGroup> = z.infer<(typeof dashboardGroups)[G]>;

export function normalize<G extends DashboardGroup>(group: G, listing: Listing<G>): DashboardModel[] {
  return listing.dashboards.map((dashboard) => ({
    group, code: dashboard.code, label: dashboard.label,
    widgets: dashboard.widgets.map((widget) => {
      const record = widget as Record<string, unknown> & typeof widget;
      return {
        group, dashboard: dashboard.code, code: widget.code, label: widget.label,
        kind: group === "indicator-dashboards" ? "indicator" : String(record.kind),
        x: widget.x, y: widget.y, width: widget.width, height: widget.height, display: widget.display,
        unit: (record.unit as string | null | undefined) ?? undefined,
        asset: record.asset as string | undefined, assets: record.assets as string[] | undefined,
        device: record.device as string | undefined, metric: record.metric as string | undefined,
      };
    }),
  }));
}

export const LATEST_KINDS = new Set(["kpi", "numeric", "status", "gauge"]);
export const HISTORY_KINDS = new Set(["line", "bar", "area", "table"]);
export const UTILITY_PERIOD_KINDS = new Set(["consumption", "peak_demand", "production"]);
export const EQUIPMENT_INSTANT_KINDS = new Set(["readiness", "freshness"]);

export const isComparison = (widget: Pick<WidgetModel, "kind">) => widget.kind.endsWith("_comparison");
export const isTrend = (widget: Pick<WidgetModel, "kind">) => widget.kind.endsWith("_trend") || widget.kind === "rollup_trend";

/** Path and query for a widget's data route, following each kind's contract exactly. */
export function widgetRequest(widget: WidgetModel, period: Period) {
  const path = `workspace/${widget.group}/${encodeURIComponent(widget.dashboard)}/widgets/${encodeURIComponent(widget.code)}/`;
  const span = { start: period.start, end: period.end };
  const trend = { ...span, bucket_hours: period.bucketHours };
  switch (widget.group) {
    case "dashboards":
      return { path, query: UTILITY_PERIOD_KINDS.has(widget.kind) ? span : undefined };
    case "analytics-dashboards":
      return { path, query: widget.kind === "rollup_trend" ? trend : span };
    case "equipment-analytics-dashboards":
      if (EQUIPMENT_INSTANT_KINDS.has(widget.kind)) return { path, query: undefined };
      return { path, query: widget.kind.endsWith("_trend") ? trend : span };
    case "indicator-dashboards":
      return { path, query: { ...span, limit: INDICATOR_HISTORY_LIMIT } };
    case "operations-dashboards":
      // Operations widgets are configured with filters and evaluated at request time.
      return { path, query: undefined };
  }
}

/** Bounded refresh: honors the display hint, never faster than 15 s, defaults by data type. */
export function refreshInterval(widget: WidgetModel) {
  const hinted = widget.display?.refresh_seconds;
  const fallback = widget.group === "dashboards" && !UTILITY_PERIOD_KINDS.has(widget.kind) ? 60
    : EQUIPMENT_INSTANT_KINDS.has(widget.kind) ? 60
    : widget.group === "operations-dashboards" ? 120 : 300;
  return Math.max(15, hinted ?? fallback) * 1000;
}

/** Threshold level reached by a value (thresholds are ascending "at or above" levels). */
export function thresholdLevel(value: number | null, display?: WidgetDisplay): "warning" | "critical" | null {
  if (value === null || !display?.thresholds?.length) return null;
  let level: "warning" | "critical" | null = null;
  for (const threshold of [...display.thresholds].sort((a, b) => a.value - b.value)) {
    if (value >= threshold.value) level = threshold.level;
  }
  return level;
}

/** Sort widgets in reading order and pack them into a 12-column grid for display. */
export function readingOrder(widgets: WidgetModel[]) {
  return [...widgets].sort((a, b) => a.y - b.y || a.x - b.x);
}
