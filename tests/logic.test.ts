import { describe, expect, it } from "vitest";
import { ApiError, retryDelay, shouldRetry } from "@/lib/api/errors";
import { belongsToIdentity, isForeignScope, resourceKey } from "@/lib/api/keys";
import { refreshInterval, thresholdLevel, widgetRequest, type WidgetModel } from "@/lib/dashboard";
import {
  addWidget, applyLayout, cleanDisplay, cloneDefinition, compatibleKinds, existingBindings, layoutProblem, matchesPublished,
  removeWidget, uniqueCode, updateWidget,
} from "@/lib/editor";
import { formatValue } from "@/lib/format";
import { flattenNavigation, resolveHref, resolveNavigation } from "@/lib/navigation";
import { bucketHoursFor, periodFor } from "@/lib/range";
import { sanitizeSelection } from "@/lib/workspace";

const U = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scopeA = { identity: U(1), tenant: U(2), organization: U(3) };

describe("tenant isolation in the query cache", () => {
  it("partitions keys by identity, tenant, organization, site and location", () => {
    const a = resourceKey(scopeA, "devices/", { page: 1 });
    const b = resourceKey({ ...scopeA, tenant: U(9) }, "devices/", { page: 1 });
    expect(a).not.toEqual(b);
    expect(a.slice(0, 6)).toEqual(["ums", U(1), U(2), U(3), "-", "-"]);
  });
  it("treats another tenant or identity as foreign but keeps wider-level keys valid", () => {
    const orgLevel = resourceKey(scopeA, "sites/");
    const siteScope = { ...scopeA, site: U(4) };
    expect(isForeignScope(orgLevel, siteScope)).toBe(false);
    expect(isForeignScope(resourceKey({ ...scopeA, site: U(5) }, "x"), siteScope)).toBe(true);
    expect(isForeignScope(resourceKey({ ...scopeA, tenant: U(8) }, "x"), scopeA)).toBe(true);
    expect(isForeignScope(resourceKey({ ...scopeA, identity: U(7) }, "x"), scopeA)).toBe(true);
    expect(belongsToIdentity(orgLevel, U(1))).toBe(true);
  });
  it("restores only well-formed, complete workspace selections", () => {
    expect(sanitizeSelection({ tenant: "x", organization: U(3) })).toEqual({});
    expect(sanitizeSelection({ tenant: U(2), site: U(4) })).toEqual({ tenant: U(2) });
    expect(sanitizeSelection({ tenant: U(2), organization: U(3), location: U(5) })).toEqual({ tenant: U(2), organization: U(3) });
  });
});

describe("retry policy (429/503 handling)", () => {
  it("retries only transient failures and never authorization errors", () => {
    expect(shouldRetry(0, new ApiError(429, "slow down"))).toBe(true);
    expect(shouldRetry(0, new ApiError(503, "down"))).toBe(true);
    expect(shouldRetry(3, new ApiError(503, "down"))).toBe(false);
    for (const status of [400, 401, 403, 404, 409]) expect(shouldRetry(0, new ApiError(status, "no"))).toBe(false);
  });
  it("honors Retry-After and otherwise backs off with bounded jitter", () => {
    expect(retryDelay(0, new ApiError(429, "", undefined, 7))).toBe(7000);
    expect(retryDelay(0, new ApiError(429, "", undefined, 10_000))).toBe(120_000);
    const delay = retryDelay(3, new ApiError(503, ""));
    expect(delay).toBeGreaterThanOrEqual(4000);
    expect(delay).toBeLessThanOrEqual(8000);
  });
});

describe("analysis periods", () => {
  it("aligns to whole hours and divides into 1–62 backend trend buckets", () => {
    const period = periodFor(24, Date.UTC(2026, 0, 1, 10, 42));
    expect(period.end).toBe("2026-01-01T10:00:00.000Z");
    expect(period.start).toBe("2025-12-31T10:00:00.000Z");
    for (const hours of [24, 168, 720, 744]) {
      const bucket = bucketHoursFor(hours);
      expect(hours % bucket).toBe(0);
      expect(hours / bucket).toBeLessThanOrEqual(62);
    }
  });
});

describe("backend-generated navigation registry", () => {
  it("maps known routes, template instances and rejects unknown or unsafe entries", () => {
    expect(resolveHref({ code: "alerts", route: "operations" })).toBe("/operations/alerts");
    expect(resolveHref({ code: "template.factory_overview", route: "utility" })).toBe("/dashboards/factory_overview");
    expect(resolveHref({ code: "template.../../admin", route: "utility" })).toBeNull();
    expect(resolveHref({ code: "x", route: "https://evil.example" })).toBeNull();
    expect(resolveHref({ code: "x", route: "__proto__" })).toBeNull();
    expect(resolveHref({ code: "group", route: null })).toBeNull();
  });
  it("marks unsupported entries and flattens only navigable ones for search", () => {
    const items = resolveNavigation([{ code: "g", label: "Group", icon: "unknown-icon", route: null, children: [
      { code: "template.ok", label: "Energy", icon: "utility", route: "utility", children: [] },
      { code: "future", label: "Future", icon: "chart", route: "future_route", children: [] },
    ] }]);
    expect(items[0].supported).toBe(true);
    expect(items[0].children[1].supported).toBe(false);
    expect(flattenNavigation(items)).toEqual([{ label: "Energy", href: "/dashboards/ok", trail: ["Group"] }]);
  });
});

const widget = (over: Partial<WidgetModel>): WidgetModel => ({ group: "dashboards", dashboard: "d", code: "w", label: "W", kind: "line",
  x: 0, y: 0, width: 4, height: 3, ...over });

describe("widget data requests follow each kind's contract", () => {
  const period = periodFor(168, Date.UTC(2026, 0, 8));
  it("sends periods only where required and buckets only for trends", () => {
    expect(widgetRequest(widget({ kind: "kpi" }), period).query).toBeUndefined();
    expect(widgetRequest(widget({ kind: "consumption" }), period).query).toEqual({ start: period.start, end: period.end });
    expect(widgetRequest(widget({ group: "equipment-analytics-dashboards", kind: "runtime_trend" }), period).query)
      .toMatchObject({ bucket_hours: 3 });
    expect(widgetRequest(widget({ group: "equipment-analytics-dashboards", kind: "runtime" }), period).query).not.toHaveProperty("bucket_hours");
    expect(widgetRequest(widget({ group: "equipment-analytics-dashboards", kind: "freshness" }), period).query).toBeUndefined();
    expect(widgetRequest(widget({ group: "operations-dashboards", kind: "recent_alerts" }), period).query).toBeUndefined();
    expect(widgetRequest(widget({ dashboard: "a/b", code: "c d" }), period).path).toBe("workspace/dashboards/a%2Fb/widgets/c%20d/");
  });
  it("bounds refresh to at least 15 seconds", () => {
    expect(refreshInterval(widget({ kind: "kpi", display: { refresh_seconds: 5 } }))).toBe(15_000);
    expect(refreshInterval(widget({ kind: "kpi" }))).toBe(60_000);
    expect(refreshInterval(widget({ kind: "consumption" }))).toBe(300_000);
  });
  it("evaluates ascending thresholds and ignores missing values", () => {
    const display = { thresholds: [{ value: 90, level: "critical" as const }, { value: 70, level: "warning" as const }] };
    expect(thresholdLevel(50, display)).toBeNull();
    expect(thresholdLevel(75, display)).toBe("warning");
    expect(thresholdLevel(95, display)).toBe("critical");
    expect(thresholdLevel(null, display)).toBeNull();
  });
});

describe("value formatting never fabricates zero", () => {
  it("returns null for missing values and keeps units", () => {
    expect(formatValue(null, "kWh")).toBeNull();
    expect(formatValue(undefined, "kW")).toBeNull();
    expect(formatValue("0", "kWh")).toBe("0 kWh");
    expect(formatValue("12.5", "%")).toBe("12.5%");
    expect(formatValue("3725", "s")).toBe("1h 2m");
  });
});

describe("dashboard editor definition operations", () => {
  const base = cloneDefinition({ navigation: [], dashboards: [{ code: "main", label: "Main", widgets: [
    { code: "power", label: "Power", kind: "kpi", device: U(1), metric: U(2), x: 0, y: 0, width: 3, height: 2 },
    { code: "trend", label: "Trend", kind: "line", device: U(1), metric: U(2), x: 3, y: 0, width: 6, height: 4, display: { decimals: 1 } },
  ] }] });

  it("validates layouts against the backend grid rules", () => {
    expect(layoutProblem([{ i: "a", x: 0, y: 0, w: 4, h: 2 }, { i: "b", x: 4, y: 0, w: 8, h: 2 }])).toBeNull();
    expect(layoutProblem([{ i: "a", x: 0, y: 0, w: 4, h: 2 }, { i: "b", x: 3, y: 1, w: 2, h: 2 }])).toMatch(/overlaps/);
    expect(layoutProblem([{ i: "a", x: 10, y: 0, w: 4, h: 2 }])).toMatch(/outside/);
    expect(layoutProblem([{ i: "a", x: 0, y: 99, w: 1, h: 2 }])).toMatch(/outside/);
  });
  it("applies layout, update, add and remove without mutating the loaded revision", () => {
    const moved = applyLayout(base, "dashboards", "main", [{ i: "power", x: 0, y: 4, w: 4, h: 2 }]);
    expect(moved.dashboards[0].widgets[0]).toMatchObject({ x: 0, y: 4, width: 4, height: 2 });
    expect(base.dashboards[0].widgets[0].y).toBe(0);
    const updated = updateWidget(base, "dashboards", "main", "trend", { label: " Trend 2 ", display: {} });
    expect(updated.dashboards[0].widgets[1].label).toBe("Trend 2");
    expect(updated.dashboards[0].widgets[1]).not.toHaveProperty("display");
    const { definition, widget: code } = addWidget(base, "main", { label: "Power", kind: "area", device: U(1), metric: U(2) });
    expect(code).toBe("power_2");
    expect(definition.dashboards[0].widgets.at(-1)).toMatchObject({ y: 4, x: 0, kind: "area" });
    expect(() => addWidget(base, "main", { label: "Bad", kind: "consumption", device: U(1), metric: U(2) })).toThrow();
    expect(removeWidget(base, "dashboards", "main", "power").dashboards[0].widgets.map((w) => w.code)).toEqual(["trend"]);
  });
  it("offers only binding-compatible kinds and reuses validated bindings", () => {
    expect(compatibleKinds("dashboards", "kpi")).toContain("line");
    expect(compatibleKinds("dashboards", "consumption")).toEqual(["consumption"]);
    expect(compatibleKinds("equipment-analytics-dashboards", "runtime")).toEqual(["runtime"]);
    expect(existingBindings(base)).toHaveLength(1);
    expect(uniqueCode("Boiler Steam (t/h)", [])).toBe("boiler_steam_t_h");
    expect(uniqueCode("123", [])).toBe("widget");
    expect(cleanDisplay({ thresholds: [] })).toBeUndefined();
  });
  it("shows live data only for widgets whose definition matches the published one", () => {
    const published = base.dashboards[0].widgets[1];
    expect(matchesPublished({ ...published, x: 6 }, published)).toBe(true);
    expect(matchesPublished({ ...published, kind: "bar" }, published)).toBe(false);
    expect(matchesPublished(published, undefined)).toBe(false);
  });
});
