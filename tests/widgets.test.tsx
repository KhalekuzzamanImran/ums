// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { renderPayload } from "@/components/dashboard/renderers";
import type { WidgetModel } from "@/lib/dashboard";

// jsdom has no canvas: the chart is replaced by its accessible summary.
vi.mock("@/components/charts/echart", () => ({
  EChart: ({ label, summary }: { label: string; summary?: string }) => <div role="img" aria-label={label}>{summary}</div>,
  baseOption: () => ({}),
}));

const w = (over: Partial<WidgetModel>): WidgetModel => ({ group: "dashboards", dashboard: "d", code: "w", label: "Widget", kind: "kpi",
  x: 0, y: 0, width: 3, height: 2, ...over });
const show = (widget: WidgetModel, payload: unknown, names: (id: string) => string | undefined = () => undefined) =>
  render(<>{renderPayload(widget, payload, names)}</>);
const A1 = "a0000000-0000-4000-8000-000000000001", A2 = "a0000000-0000-4000-8000-000000000002";

describe("dashboard widget engine", () => {
  it("shows missing telemetry as unavailable, never zero", () => {
    show(w({ kind: "kpi" }), { results: [], truncated: false });
    expect(screen.getByText("No data available")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\b0\b/);
  });

  it("renders the latest reading with unit, quality and age", () => {
    show(w({ kind: "numeric", display: { decimals: 1 } }), { results: [{ value: "412.53", unit: "kW", quality: "GOOD", observed_at: "2026-01-01T00:00:00Z", age_seconds: 45 }], truncated: false });
    expect(screen.getByText("412.5 kW")).toBeInTheDocument();
    expect(screen.getByText("45s ago")).toBeInTheDocument();
  });

  it("flags threshold breaches with an accessible label", () => {
    show(w({ display: { thresholds: [{ value: 80, level: "critical" }] } }), { results: [{ value: 95, unit: "%", quality: "GOOD", observed_at: "2026-01-01T00:00:00Z" }], truncated: false });
    expect(screen.getByText("Critical threshold")).toBeInTheDocument();
  });

  it("shows the completeness reason for a null utility quantity", () => {
    show(w({ kind: "consumption" }), { quantity: null, unit: "kWh", completeness: "MISSING_BOUNDARY" });
    expect(screen.getByText("No data available")).toBeInTheDocument();
    expect(screen.getByText("Reason: Missing boundary")).toBeInTheDocument();
  });

  it("marks stale freshness explicitly", () => {
    show(w({ group: "equipment-analytics-dashboards", kind: "freshness" }), { kind: "freshness", value: null, unit: "s", completeness: "STALE", sources: [], roles: [] });
    expect(screen.getByText("Stale")).toBeInTheDocument();
  });

  it("renders a single-asset value and a multi-asset comparison by kind", () => {
    show(w({ group: "equipment-analytics-dashboards", kind: "availability", asset: A1 }), { kind: "availability", value: "97.5", unit: "%", completeness: "COMPLETE", sources: [], roles: [], comparison: null });
    expect(screen.getByText("97.5%")).toBeInTheDocument();
    show(w({ group: "equipment-analytics-dashboards", kind: "availability_comparison", label: "Gensets", assets: [A1, A2] }),
      { kind: "availability_comparison", value: null, unit: null, completeness: "PARTIAL", sources: [], roles: [],
        comparison: [{ asset: A1, value: "90", unit: "%", completeness: "COMPLETE" }, { asset: A2, value: null, unit: "%", completeness: "NO_DATA" }] },
      (id) => (id === A1 ? "Gas genset 1" : undefined));
    expect(screen.getByRole("img", { name: "Gensets" })).toHaveTextContent("Gas genset 1: 90%; Asset a0000000: no data");
  });

  it("refuses to chart readings with different units", () => {
    show(w({ kind: "line" }), { results: [
      { value: 1, unit: "kW", quality: "GOOD", observed_at: "2026-01-01T00:00:00Z" },
      { value: 2, unit: "MW", quality: "GOOD", observed_at: "2026-01-01T01:00:00Z" }], truncated: false });
    expect(screen.getByRole("alert")).toHaveTextContent("different units");
  });

  it("handles unknown widget kinds and unexpected payloads safely", () => {
    show(w({ kind: "future_kind" }), {});
    expect(screen.getByText(/not supported by this version/)).toBeInTheDocument();
    show(w({ kind: "__proto__" }), {});
    expect(screen.getAllByText(/not supported by this version/)).toHaveLength(2);
    show(w({ kind: "consumption" }), { quantity: 5 });
    expect(screen.getByText(/unexpected format/)).toBeInTheDocument();
  });

  it("summarizes operations counts and recent alerts", () => {
    show(w({ group: "operations-dashboards", kind: "critical_alerts" }), { kind: "critical_alerts", counts: { critical: 3 } });
    expect(screen.getByText("3")).toBeInTheDocument();
  });
});
