import { describe, expect, it } from "vitest";
import { errorMessage, validationDetail } from "@/lib/api/errors";
import { alertFeed, equipmentData, workOrderFeed } from "@/lib/api/schemas";
import { INDICATOR_HISTORY_LIMIT, widgetRequest, type WidgetModel } from "@/lib/dashboard";

// Regressions found by UI-04 against the real backend (payload shapes copied from it).
describe("backend payload contracts", () => {
  it("accepts equipment results whose optional arrays are null", () => {
    const parsed = equipmentData.parse({
      kind: "intensity", value: "7.9996908", unit: "kWh/kg", completeness: "COMPLETE",
      start: "2026-12-06T04:00:00Z", end: "2026-12-07T04:00:00Z", evaluated_at: null,
      sources: [{ role: "energy", device: "5f6853aa-a251-452f-8ba5-cda743ed1813", metric: "348ff618-a00d-4ae1-8663-bc7992f9c500",
        quantity: "1552.50", unit: "kWh", completeness: "COMPLETE", quality: null, observed_at: null }],
      roles: null, comparison: null, buckets: null,
    });
    expect(parsed.roles).toEqual([]);
    expect(parsed.sources).toHaveLength(1);
  });

  it("parses the organization alarm and work-order feeds with exact totals", () => {
    const alertRow = { id: "7a69ee6c-d6e6-4840-b02e-40e42ceb7267", rule: "383d17d9-d906-4736-a59a-7501167b53f4",
      site: "ce47ea04-d769-437a-b134-6a397da08ab2", device: "5f6853aa-a251-452f-8ba5-cda743ed1813", status: "OPEN",
      severity: "WARNING", title: "High genset energy", first_triggered_at: "2026-12-07T04:07:24Z",
      last_triggered_at: "2026-12-07T04:07:24Z", acknowledged_at: null, resolved_at: null };
    expect(alertFeed.parse({ results: [alertRow], total: 1, truncated: false }).total).toBe(1);
    expect(() => alertFeed.parse({ results: [alertRow], truncated: false })).toThrow();
    expect(workOrderFeed.parse({ results: [], total: 0, truncated: false }).results).toEqual([]);
  });

  it("bounds indicator history requests to the endpoint limit", () => {
    const widget = { group: "indicator-dashboards", dashboard: "executive", kind: "indicator", code: "i", label: "I",
      x: 0, y: 0, width: 4, height: 2 } as unknown as WidgetModel;
    const request = widgetRequest(widget, { start: "a", end: "b", hours: 24, bucketHours: 1 });
    expect(request.query).toMatchObject({ limit: INDICATOR_HISTORY_LIMIT });
    expect(INDICATOR_HISTORY_LIMIT).toBeLessThanOrEqual(20);
  });
});

describe("validation messages", () => {
  it("shows the backend's first validation detail instead of a generic message", () => {
    const body = { error: { status_code: 400, details: { "X-Organization-ID": "A valid UUID is required." } } };
    expect(errorMessage(400, body)).toBe("X-Organization-ID: A valid UUID is required.");
    expect(errorMessage(400, { error: { details: { limit: ["Ensure this value is less than or equal to 20."] } } }))
      .toBe("limit: Ensure this value is less than or equal to 20.");
    expect(validationDetail({ detail: "Use a lookback of 1 to 744 hours." })).toBe("Use a lookback of 1 to 744 hours.");
    expect(errorMessage(400, { error: { details: {} } })).toBe("The request was rejected as invalid.");
    // Authorization failures never echo details.
    expect(errorMessage(403, { error: { details: { secret: ["x"] } } })).toBe("You do not have permission to access this resource.");
  });
});

describe("navigation pruning", () => {
  it("hides dashboard entries the scope cannot read and empty groups, but keeps everything while unknown", async () => {
    const { pruneUnreadableDashboards, resolveNavigation } = await import("@/lib/navigation");
    const items = resolveNavigation([
      { code: "utility", label: "Utilities", icon: "utility", route: null, children: [
        { code: "template.electricity", label: "Electricity", icon: "utility", route: "utility", children: [] },
        { code: "template.steam", label: "Steam", icon: "utility", route: "utility", children: [] },
      ] },
      { code: "exec", label: "Executive", icon: "chart", route: null, children: [
        { code: "template.executive", label: "Executive", icon: "chart", route: "analytics", children: [] },
      ] },
    ] as never);
    const pruned = pruneUnreadableDashboards(items, new Set(["electricity"]));
    expect(pruned.map((item) => item.label)).toEqual(["Utilities"]);
    expect(pruned[0].children.map((item) => item.label)).toEqual(["Electricity"]);
    expect(pruneUnreadableDashboards(items, null)).toBe(items);
  });
});

describe("hierarchy payloads", () => {
  it("accepts top-level locations without a parent field, as DRF serializes them", async () => {
    const { locationPage } = await import("@/lib/api/schemas");
    const parsed = locationPage.parse({ count: 1, next: null, previous: null, results: [{ public_id: "edee336e-ccb3-488d-a178-0c18e368aa55",
      site: "32acf725-f9c5-4aac-803e-2aec0633bfe5", code: "PH", name: "Power house", description: "", location_type: "building", is_active: true }] });
    expect(parsed.results[0].parent_location).toBeNull();
  });
});
