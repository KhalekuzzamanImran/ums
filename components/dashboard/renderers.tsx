"use client";

import { ArrowUpRight, CheckCircle2, CircleAlert, CircleDashed, Clock3 } from "lucide-react";
import type { ReactNode } from "react";
import { z } from "zod";
import { baseOption, EChart, type ChartTokens } from "@/components/charts/echart";
import { Badge, StatusDot, type Tone } from "@/components/ui/badge";
import {
  emissionHistory, equipmentData, indicatorHistory, operationsData, rollupTotal, rollupTrend, telemetryData, utilityPeriod,
} from "@/lib/api/schemas";
import {
  EQUIPMENT_INSTANT_KINDS, HISTORY_KINDS, isComparison, LATEST_KINDS, thresholdLevel, UTILITY_PERIOD_KINDS, type WidgetModel,
} from "@/lib/dashboard";
import { formatAge, formatDateTime, formatValue, humanize, toNumber } from "@/lib/format";
import { cn, shortId } from "@/lib/utils";

export type RenderContext = { widget: WidgetModel; names: (id: string) => string | undefined };
type Renderer<T extends z.ZodType = z.ZodType> = { schema: T; render: (data: z.infer<T>, context: RenderContext) => ReactNode };
const renderer = <T extends z.ZodType>(schema: T, render: (data: z.infer<T>, context: RenderContext) => ReactNode): Renderer =>
  ({ schema, render: render as Renderer["render"] });

/* ---------- completeness and value primitives ---------- */
const GOOD = new Set(["COMPLETE", "FRESH", "CONFIGURED", "GOOD"]);
const BAD = new Set(["INVALID_QUALITY", "FUTURE_TIMESTAMP", "QUALITY", "BAD", "INVALID"]);

export function completenessTone(status: string): Tone {
  if (GOOD.has(status)) return "success";
  if (BAD.has(status)) return "critical";
  if (status === "PARTIAL" || status === "STALE" || status === "UNCERTAIN" || status === "NOT_CONFIGURED") return "warning";
  return "neutral";
}

export function Completeness({ status, always }: { status: string; always?: boolean }) {
  if (GOOD.has(status) && !always) return null;
  const Icon = GOOD.has(status) ? CheckCircle2 : BAD.has(status) ? CircleAlert : status === "STALE" ? Clock3 : CircleDashed;
  return <Badge tone={completenessTone(status)} title="Data completeness reported by the service"><Icon />{humanize(status)}</Badge>;
}

export function NoData({ reason, compact }: { reason?: string; compact?: boolean }) {
  return <div className={cn("flex flex-col items-start gap-1", compact ? "" : "py-1")}>
    <p className="text-sm font-medium text-muted-foreground">No data available</p>
    {reason && <p className="text-xs text-subtle-foreground">Reason: {humanize(reason)}</p>}
  </div>;
}

function Value({ value, unit, widget, status, caption }:
  { value: string | number | boolean | null; unit?: string | null; widget: WidgetModel; status?: string; caption?: ReactNode }) {
  const text = formatValue(value, unit, { decimals: widget.display?.decimals, format: widget.display?.format });
  const level = thresholdLevel(typeof value === "boolean" ? null : toNumber(value), widget.display);
  if (text === null) return <div className="space-y-2"><NoData reason={status} />{caption}</div>;
  return <div className="flex h-full flex-col justify-between gap-2">
    <div>
      <p className={cn("tabular text-3xl font-semibold leading-none tracking-tight",
        level === "critical" ? "text-critical" : level === "warning" ? "text-warning" : "text-foreground")}>{text}</p>
      {level && <Badge className="mt-2" tone={level}><CircleAlert />{level === "critical" ? "Critical threshold" : "Warning threshold"}</Badge>}
    </div>
    <div className="flex flex-wrap items-center gap-1.5">{status && <Completeness status={status} />}{caption}</div>
  </div>;
}

/* ---------- chart builders ---------- */
type Point = { at: string; value: number | null };

function timeSeries(points: Point[], unit: string | null | undefined, style: "line" | "area" | "bar", label: string) {
  return (tokens: ChartTokens) => {
    const base = baseOption(tokens) as Record<string, object>;
    return {
      ...base,
      tooltip: { ...base.tooltip, valueFormatter: (v: unknown) => (v === null || v === undefined ? "No data" : formatValue(v as number, unit) ?? "No data") },
      xAxis: { ...base.xAxis, type: "time" },
      yAxis: { ...base.yAxis, type: "value", name: unit ?? undefined, nameTextStyle: { color: tokens.axis, fontSize: 10, align: "left" }, scale: style !== "bar" },
      series: [{
        name: label, type: style === "bar" ? "bar" : "line", showSymbol: points.length < 40, symbolSize: 5, connectNulls: false,
        smooth: false, barMaxWidth: 18, itemStyle: { borderRadius: style === "bar" ? [3, 3, 0, 0] : 0 },
        areaStyle: style === "area" ? { opacity: 0.12 } : undefined, lineStyle: { width: 2 },
        // Missing values stay null so the chart shows a gap instead of a fabricated zero.
        data: points.map((point) => [point.at, point.value]),
      }],
    };
  };
}

function categoryBars(rows: { label: string; value: number | null; status: string }[], unit: string | null | undefined, label: string) {
  return (tokens: ChartTokens) => {
    const base = baseOption(tokens) as Record<string, object>;
    return {
      ...base,
      tooltip: { ...base.tooltip, valueFormatter: (v: unknown) => (v === null || v === undefined ? "No data" : formatValue(v as number, unit) ?? "No data") },
      grid: { left: 8, right: 16, top: 8, bottom: 8, containLabel: true },
      xAxis: { ...base.yAxis, type: "value", name: unit ?? undefined, nameTextStyle: { color: tokens.axis, fontSize: 10 } },
      yAxis: { ...base.xAxis, type: "category", inverse: true, data: rows.map((row) => row.label),
        axisLabel: { color: tokens.axis, fontSize: 11, width: 110, overflow: "truncate" } },
      series: [{ name: label, type: "bar", barMaxWidth: 16, itemStyle: { borderRadius: [0, 3, 3, 0] },
        data: rows.map((row) => ({ value: row.value, itemStyle: row.status !== "COMPLETE" ? { opacity: 0.45 } : undefined })) }],
    };
  };
}

function donut(rows: { label: string; value: number }[], unit: string | null | undefined, label: string) {
  return (tokens: ChartTokens) => ({
    color: tokens.series,
    tooltip: { trigger: "item", backgroundColor: tokens.surface, borderColor: tokens.border, textStyle: { color: tokens.text, fontSize: 12 },
      valueFormatter: (v: unknown) => formatValue(v as number, unit) ?? "No data" },
    legend: { orient: "vertical", right: 0, top: "middle", textStyle: { color: tokens.muted, fontSize: 11 }, itemWidth: 10, itemHeight: 10, icon: "circle" },
    series: [{ name: label, type: "pie", radius: ["55%", "80%"], center: ["35%", "50%"], avoidLabelOverlap: true,
      label: { show: false }, itemStyle: { borderColor: tokens.surface, borderWidth: 2 },
      data: rows.map((row) => ({ name: row.label, value: row.value })) }],
  });
}

function gauge(value: number, max: number, unit: string | null | undefined, widget: WidgetModel) {
  return (tokens: ChartTokens) => {
    const stops = [...(widget.display?.thresholds ?? [])].sort((a, b) => a.value - b.value);
    const color: [number, string][] = [];
    let previous = tokens.success;
    for (const stop of stops) {
      color.push([Math.min(1, stop.value / max), previous]);
      previous = stop.level === "critical" ? tokens.critical : tokens.warning;
    }
    color.push([1, previous]);
    return {
      series: [{ type: "gauge", min: 0, max, startAngle: 210, endAngle: -30, radius: "95%", center: ["50%", "58%"],
        axisLine: { lineStyle: { width: 10, color } }, pointer: { width: 4, itemStyle: { color: tokens.text } },
        axisTick: { show: false }, splitLine: { length: 8, lineStyle: { color: tokens.grid } },
        axisLabel: { color: tokens.axis, fontSize: 10, distance: 14 }, anchor: { show: true, size: 8, itemStyle: { color: tokens.text } },
        detail: { valueAnimation: false, fontSize: 18, fontWeight: 600, color: tokens.text, offsetCenter: [0, "40%"],
          formatter: (v: number) => formatValue(v, unit, { decimals: widget.display?.decimals }) ?? "" },
        data: [{ value }] }],
    };
  };
}

function units(values: (string | null | undefined)[]) {
  return [...new Set(values.filter((u): u is string => !!u))];
}

function MixedUnits({ found }: { found: string[] }) {
  return <p role="alert" className="text-xs text-warning">This widget returned readings in different units ({found.join(", ")}); they are not combined in one chart.</p>;
}

/* ---------- renderers by family ---------- */
const latest = renderer(telemetryData, (data, { widget }) => {
  const reading = data.results[0];
  if (!reading) return <NoData reason="NO_DATA" />;
  const quality = <><Badge tone={reading.quality === "GOOD" ? "success" : completenessTone(reading.quality)}>
    <StatusDot tone={reading.quality === "GOOD" ? "success" : completenessTone(reading.quality)} />{humanize(reading.quality)}</Badge>
    <span className="text-[11px] text-muted-foreground" title={formatDateTime(reading.observed_at)}>
      {reading.age_seconds !== undefined && reading.age_seconds !== null ? formatAge(reading.age_seconds) : formatDateTime(reading.observed_at)}</span></>;
  if (widget.kind === "status" || widget.display?.format === "state" || typeof reading.value === "boolean") {
    return <div className="flex h-full flex-col justify-between gap-2">
      <p className="text-2xl font-semibold">{formatValue(reading.value, null, { format: "state" }) ?? "—"}</p>
      <div className="flex flex-wrap items-center gap-1.5">{quality}</div>
    </div>;
  }
  const number = toNumber(reading.value as string | number | null);
  if (widget.kind === "gauge" && number !== null) {
    const thresholds = widget.display?.thresholds ?? [];
    const max = widget.display?.format === "percent" || reading.unit === "%" ? 100
      : thresholds.length ? Math.max(...thresholds.map((t) => t.value)) * 1.25 : null;
    if (max !== null) return <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1"><EChart label={widget.label} summary={formatValue(number, reading.unit) ?? undefined}
        build={gauge(number, max, reading.unit, widget)} /></div>
      <div className="flex flex-wrap items-center gap-1.5">{quality}</div>
    </div>;
  }
  return <Value value={reading.value as string | number | null} unit={reading.unit} widget={widget} caption={quality} />;
});

const history = renderer(telemetryData, (data, { widget }) => {
  if (!data.results.length) return <NoData reason="NO_DATA" />;
  const found = units(data.results.map((r) => r.unit));
  const truncated = data.truncated && <p className="text-[11px] text-warning">Showing the newest readings only; the period has more data.</p>;
  if (widget.kind === "table") {
    return <div className="flex h-full flex-col gap-1">
      <div className="min-h-0 flex-1 overflow-auto scrollbar-thin">
        <table className="w-full text-xs"><thead className="sticky top-0 bg-surface text-left text-muted-foreground">
          <tr><th className="py-1 font-medium">Observed</th><th className="py-1 text-right font-medium">Value</th><th className="py-1 pl-3 font-medium">Quality</th></tr></thead>
          <tbody>{data.results.map((row, i) => <tr key={i} className="border-t border-border">
            <td className="py-1 text-muted-foreground">{formatDateTime(row.observed_at)}</td>
            <td className="tabular py-1 text-right">{formatValue(row.value as string | number | boolean | null, row.unit, { decimals: widget.display?.decimals }) ?? "—"}</td>
            <td className="py-1 pl-3"><Badge tone={row.quality === "GOOD" ? "success" : completenessTone(row.quality)}>{humanize(row.quality)}</Badge></td>
          </tr>)}</tbody></table>
      </div>{truncated}</div>;
  }
  if (found.length > 1) return <MixedUnits found={found} />;
  const points = [...data.results].reverse().map((row) => ({ at: row.observed_at, value: toNumber(row.value as string | number | null) }));
  const style = widget.kind === "area" ? "area" : widget.kind === "bar" ? "bar" : "line";
  return <div className="flex h-full flex-col gap-1">
    <div className="min-h-0 flex-1"><EChart label={widget.label} summary={`${points.length} readings in ${found[0] ?? "no unit"}`}
      build={timeSeries(points, found[0], style, widget.label)} /></div>{truncated}</div>;
});

const period = renderer(utilityPeriod, (data, { widget }) =>
  <Value value={data.quantity} unit={data.unit} widget={widget} status={data.completeness}
    caption={widget.kind === "peak_demand" ? <span className="text-[11px] text-muted-foreground">Peak in period</span> : undefined} />);

const rollup = renderer(rollupTotal, (data, { widget, names }) => {
  if (widget.kind === "site_comparison") {
    const rows = data.sites.map((site) => ({ label: names(site.site) ?? `Site ${shortId(site.site)}`, value: toNumber(site.quantity), status: site.completeness }));
    return <div className="flex h-full flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2"><span className="tabular text-lg font-semibold">
        {formatValue(data.quantity, data.unit, { decimals: widget.display?.decimals }) ?? "No total"}</span><Completeness status={data.completeness} /></div>
      {rows.length ? <div className="min-h-0 flex-1"><EChart label={widget.label} build={categoryBars(rows, data.unit, widget.label)}
        summary={rows.map((r) => `${r.label}: ${formatValue(r.value, data.unit) ?? "no data"}`).join("; ")} /></div>
        : <NoData reason="NO_DATA" />}
      {rows.some((r) => r.status !== "COMPLETE") && <p className="text-[11px] text-muted-foreground">Faded bars have incomplete data.</p>}
    </div>;
  }
  if (widget.kind === "utility_distribution") {
    const rows = data.sources.flatMap((source) => {
      const share = toNumber(source.converted_quantity ?? source.quantity);
      return share === null ? [] : [{ label: names(source.device) ?? `Source ${shortId(source.device)}`, value: share }];
    });
    const missing = data.sources.length - rows.length;
    return <div className="flex h-full flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2"><span className="tabular text-lg font-semibold">
        {formatValue(data.quantity, data.unit) ?? "No total"}</span><Completeness status={data.completeness} /></div>
      {rows.length ? <div className="min-h-0 flex-1"><EChart label={widget.label} build={donut(rows, data.unit, widget.label)}
        summary={rows.map((r) => `${r.label}: ${formatValue(r.value, data.unit)}`).join("; ")} /></div> : <NoData reason="NO_DATA" />}
      {missing > 0 && <p className="text-[11px] text-muted-foreground">{missing} source{missing > 1 ? "s" : ""} without data are not shown.</p>}
    </div>;
  }
  return <Value value={data.quantity} unit={data.unit} widget={widget} status={data.completeness}
    caption={<span className="text-[11px] text-muted-foreground">{data.sources.length} metered source{data.sources.length === 1 ? "" : "s"}</span>} />;
});

const quantityTrend = renderer(rollupTrend, (data, { widget }) => {
  const points = data.buckets.map((bucket) => ({ at: bucket.start, value: toNumber(bucket.quantity) }));
  const incomplete = data.buckets.filter((bucket) => bucket.completeness !== "COMPLETE").length;
  if (!points.some((p) => p.value !== null)) return <NoData reason="NO_DATA" />;
  return <div className="flex h-full flex-col gap-1">
    <div className="min-h-0 flex-1"><EChart label={widget.label} build={timeSeries(points, data.unit, "bar", widget.label)}
      summary={`${points.length} intervals in ${data.unit}`} /></div>
    {incomplete > 0 && <p className="text-[11px] text-warning">{incomplete} of {points.length} intervals are incomplete; gaps are shown as missing, not zero.</p>}
  </div>;
});

const emissions = renderer(emissionHistory, (data) => data.results.length
  ? <div className="h-full overflow-auto text-xs scrollbar-thin"><ul className="divide-y divide-border">{data.results.slice(0, 20).map((row, i) =>
    <li key={i} className="flex justify-between gap-3 py-1.5"><span className="text-muted-foreground">{formatDateTime(String(row.end ?? row.start ?? ""))}</span>
      <span className="tabular">{formatValue(row.value as string | null, row.unit as string | undefined) ?? "No data"}</span></li>)}</ul></div>
  : <NoData reason="NO_DATA" />);

const equipment = renderer(equipmentData, (data, { widget, names }) => {
  if (widget.kind === "readiness") {
    return <div className="flex h-full flex-col gap-2">
      <Completeness status={data.completeness} always />
      <ul className="min-h-0 flex-1 space-y-1 overflow-auto text-xs scrollbar-thin">{data.roles.map((role) => <li key={role.role} className="flex items-center justify-between gap-2">
        <span className="truncate">{humanize(role.role)}{role.required && <span className="text-critical"> *</span>}</span>
        <Badge tone={role.state === "BOUND" || role.state === "CONFIGURED" ? "success" : role.required ? "critical" : "warning"}>{humanize(role.state)}</Badge></li>)}</ul>
    </div>;
  }
  if (widget.kind === "freshness") {
    const source = data.sources[0];
    return <div className="flex h-full flex-col justify-between gap-2">
      <div className="flex items-center gap-2"><StatusDot tone={completenessTone(data.completeness)} />
        <span className="text-xl font-semibold">{humanize(data.completeness)}</span></div>
      <p className="text-xs text-muted-foreground">{data.value !== null ? `Last reading ${formatAge(toNumber(data.value))}`
        : source?.observed_at ? `Last reading ${formatDateTime(source.observed_at)}` : "No reading has been received."}</p>
    </div>;
  }
  if (isComparison(widget)) {
    const rows = (data.comparison ?? []).map((row) => ({ label: names(row.asset) ?? `Asset ${shortId(row.asset)}`, value: toNumber(row.value), status: row.completeness }));
    const found = units((data.comparison ?? []).map((row) => row.unit));
    if (found.length > 1) return <MixedUnits found={found} />;
    if (!rows.some((row) => row.value !== null)) return <NoData reason={data.completeness} />;
    return <div className="flex h-full flex-col gap-1">
      <div className="min-h-0 flex-1"><EChart label={widget.label} build={categoryBars(rows, found[0], widget.label)}
        summary={rows.map((r) => `${r.label}: ${formatValue(r.value, found[0]) ?? "no data"}`).join("; ")} /></div>
      {data.completeness !== "COMPLETE" && <p className="text-[11px] text-muted-foreground">Faded bars have incomplete data.</p>}
    </div>;
  }
  if (data.buckets) {
    const points = data.buckets.map((bucket) => ({ at: bucket.start, value: toNumber(bucket.value) }));
    if (!points.some((p) => p.value !== null)) return <NoData reason={data.completeness} />;
    return <div className="flex h-full flex-col gap-1">
      <div className="min-h-0 flex-1"><EChart label={widget.label} build={timeSeries(points, data.unit, "line", widget.label)}
        summary={`${points.length} intervals`} /></div>
      {data.completeness !== "COMPLETE" && <p className="text-[11px] text-warning">Some intervals are incomplete and shown as gaps.</p>}
    </div>;
  }
  return <Value value={data.value} unit={data.unit} widget={widget} status={data.completeness}
    caption={data.sources.length ? <span className="text-[11px] text-muted-foreground">{data.sources.map((s) => humanize(s.role)).join(" · ")}</span> : undefined} />;
});

const operations = renderer(operationsData, (data, { widget, names }) => {
  if (data.kind === "alert_trend" && data.buckets) {
    const points = data.buckets.map((bucket) => ({ at: bucket.start, value: bucket.count }));
    return <div className="flex h-full flex-col gap-1">
      <p className="tabular text-lg font-semibold">{data.counts.triggered ?? 0} <span className="text-xs font-normal text-muted-foreground">triggered</span></p>
      <div className="min-h-0 flex-1"><EChart label={widget.label} build={timeSeries(points, null, "bar", widget.label)} summary={`${points.length} intervals`} /></div>
    </div>;
  }
  if (data.kind === "recent_alerts") {
    return <div className="flex h-full flex-col gap-1">
      <p className="text-xs text-muted-foreground">{data.counts.total ?? 0} authorized alerts{data.truncated ? ", newest 10 shown" : ""}</p>
      <ul className="min-h-0 flex-1 divide-y divide-border overflow-auto text-xs scrollbar-thin">{(data.items ?? []).map((item) => <li key={item.id} className="flex items-center gap-2 py-1.5">
        <StatusDot tone={item.severity === "CRITICAL" ? "critical" : item.severity === "WARNING" ? "warning" : "info"} />
        <span className="flex-1 truncate">{names(item.device) ?? `Device ${shortId(item.device)}`}</span>
        <Badge tone={item.status === "ACTIVE" || item.status === "TRIGGERED" ? "critical" : "neutral"}>{humanize(item.status)}</Badge>
        <span className="text-muted-foreground">{formatDateTime(item.last_triggered_at)}</span></li>)}</ul>
    </div>;
  }
  const entries = Object.entries(data.counts);
  const incomplete = data.complete === false && <p className="text-[11px] text-warning">The count may be incomplete.</p>;
  if (entries.length === 1) {
    const [key, count] = entries[0];
    const href = /work_order/.test(data.kind) ? "/operations/maintenance" : /notification/.test(data.kind) ? "/operations/notifications" : "/operations/alerts";
    return <div className="flex h-full flex-col justify-between gap-2">
      <p className={cn("tabular text-3xl font-semibold leading-none", count > 0 && /critical|overdue/.test(data.kind) && "text-critical")}>{count}</p>
      <div className="flex items-center justify-between gap-2"><span className="text-[11px] text-muted-foreground">{humanize(key)}</span>
        <a href={href} className="inline-flex items-center text-[11px] font-medium text-primary hover:underline">View<ArrowUpRight className="size-3" /></a></div>
      {incomplete}
    </div>;
  }
  const rows = entries.filter(([, count]) => count > 0).map(([key, count]) => ({ label: humanize(key), value: count }));
  return rows.length ? <div className="flex h-full flex-col"><div className="min-h-0 flex-1">
    <EChart label={widget.label} build={donut(rows, null, widget.label)} summary={rows.map((r) => `${r.label}: ${r.value}`).join("; ")} /></div>{incomplete}</div>
    : <p className="text-sm text-muted-foreground">No items in this scope.</p>;
});

const indicator = renderer(indicatorHistory, (data, { widget }) => {
  if (!data.results.length) return <NoData reason="NO_DATA" />;
  const ordered = [...data.results].sort((a, b) => a.end.localeCompare(b.end));
  const last = ordered.at(-1)!;
  if (ordered.length < 3 || widget.height <= 2) return <Value value={last.value} unit={last.unit} widget={widget} status={last.quality === "GOOD" ? undefined : last.quality} />;
  const found = units(ordered.map((r) => r.unit));
  if (found.length > 1) return <MixedUnits found={found} />;
  return <div className="flex h-full flex-col gap-1">
    <p className="tabular text-lg font-semibold">{formatValue(last.value, last.unit, { decimals: widget.display?.decimals }) ?? "No data"}</p>
    <div className="min-h-0 flex-1"><EChart label={widget.label} build={timeSeries(ordered.map((r) => ({ at: r.end, value: toNumber(r.value) })), found[0], "line", widget.label)} /></div>
  </div>;
});

/** The renderer for a widget, or null when this version of the application cannot render its kind. */
export function rendererFor(widget: Pick<WidgetModel, "group" | "kind">): Renderer | null {
  switch (widget.group) {
    case "dashboards":
      if (LATEST_KINDS.has(widget.kind)) return latest;
      if (HISTORY_KINDS.has(widget.kind)) return history;
      if (UTILITY_PERIOD_KINDS.has(widget.kind)) return period;
      return null;
    case "analytics-dashboards":
      if (widget.kind === "rollup_trend") return quantityTrend;
      if (widget.kind === "emissions") return emissions;
      return ["rollup_total", "site_comparison", "utility_distribution"].includes(widget.kind) ? rollup : null;
    case "equipment-analytics-dashboards":
      return /^(runtime|availability|energy_efficiency|intensity|energy_intensity|specific_fuel_consumption|readiness|freshness)$/.test(widget.kind)
        || /_(trend|comparison)$/.test(widget.kind) || EQUIPMENT_INSTANT_KINDS.has(widget.kind) ? equipment : null;
    case "operations-dashboards":
      return /^(active_alerts|critical_alerts|unacknowledged_alerts|alert_severity|open_work_orders|overdue_work_orders|work_order_status|unread_notifications|alert_trend|recent_alerts)$/.test(widget.kind)
        ? operations : null;
    case "indicator-dashboards":
      return indicator;
  }
}

export function renderPayload(widget: WidgetModel, payload: unknown, names: RenderContext["names"]): ReactNode {
  const selected = rendererFor(widget);
  if (!selected) return <p className="text-xs text-muted-foreground">This widget type ({widget.kind}) is not supported by this version of the application.</p>;
  const parsed = selected.schema.safeParse(payload);
  if (!parsed.success) return <p role="alert" className="text-xs text-warning">This widget returned data in an unexpected format.</p>;
  return selected.render(parsed.data, { widget, names });
}
