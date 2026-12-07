import { describe, expect, it } from "vitest";
import { hitDestination } from "@/components/shell/topbar";
import { defaultSite, workspaceRecords } from "@/components/workspace/use-hierarchy";
import { accessibleWorkspaces, searchResult, type ReportDefinition } from "@/lib/api/schemas";
import { buildReportParameters, editableParameters, takesMeasurement } from "@/lib/reports";

const ids = Array.from({ length: 8 }, (_, i) => `00000000-0000-4000-8000-00000000000${i}`);
const node = (id: string, code: string, extra = {}) => ({ id, code, name: code.toUpperCase(), parent: null, granted: true, ...extra });

describe("workspace discovery (UI-08)", () => {
  const document = accessibleWorkspaces.parse({
    truncated: false,
    organizations: [{
      id: ids[0], code: "org", name: "Org", access: "RESTRICTED", truncated: false, units: [],
      sites: [node(ids[1], "plant", { granted: false })],
      locations: [node(ids[2], "hall", { site: ids[1] }), node(ids[3], "orphan", { site: null })],
    }],
  });
  const entry = document.organizations[0];

  it("maps discovery nodes onto the selector's records and drops locations without a site", () => {
    const records = workspaceRecords(entry);
    expect(records.sites).toEqual([{ public_id: ids[1], concern: "", code: "plant", name: "PLANT" }]);
    expect(records.locations.map((l) => l.public_id)).toEqual([ids[2]]);
    expect(records.locations[0].site).toBe(ids[1]);
  });

  it("opens the only container site for a location-restricted user and nothing for organization access", () => {
    expect(defaultSite(entry)).toBe(ids[1]);
    expect(defaultSite({ ...entry, access: "ORGANIZATION" })).toBeNull();
    expect(defaultSite({ ...entry, sites: [...entry.sites, node(ids[4], "other")] })).toBeNull();
  });

  it("rejects an unknown access level", () => {
    expect(() => accessibleWorkspaces.parse({ truncated: false, organizations: [{ ...entry, access: "ALL" }] })).toThrow();
  });
});

describe("report parameters (UI-10)", () => {
  const definition: ReportDefinition = {
    id: ids[5], code: "history", name: "History", description: "", data_source: "TELEMETRY_HISTORY",
    allowed_formats: ["CSV", "XLSX"], default_format: "CSV", requires_period: true,
    parameters: [
      { key: "device", label: "Device", data_type: "uuid", required: true, validation: {} },
      { key: "metric", label: "Measurement", data_type: "uuid", required: true, validation: {} },
      { key: "start", label: "Start", data_type: "datetime", required: true, validation: {} },
      { key: "end", label: "End", data_type: "datetime", required: true, validation: {} },
      { key: "note", label: "Note", data_type: "string", required: false, validation: {} },
    ],
  };
  const period = { start: "2026-12-06T00:00:00Z", end: "2026-12-07T00:00:00Z" };

  it("takes the period from the workspace instead of user input", () => {
    expect(editableParameters(definition).map((p) => p.key)).toEqual(["device", "metric", "note"]);
    expect(takesMeasurement(definition)).toBe(true);
  });

  it("reports missing required parameters instead of sending the request", () => {
    const built = buildReportParameters(definition, { device: ids[6] }, period);
    expect(built.problems).toEqual({ metric: "Measurement is required." });
  });

  it("builds trimmed parameters with the period and omits empty optional values", () => {
    const built = buildReportParameters(definition, { device: ` ${ids[6]} `, metric: ids[7], note: "", start: "ignored" }, period);
    expect(built.problems).toEqual({});
    expect(built.parameters).toEqual({ device: ids[6], metric: ids[7], ...period });
  });

  it("does not add a period for definitions that do not declare one", () => {
    const built = buildReportParameters({ ...definition, requires_period: false, parameters: [] }, {}, period);
    expect(built.parameters).toEqual({});
  });
});

describe("global search (UI-11)", () => {
  it("routes each resource type to the page that re-authorizes it", () => {
    const hits = searchResult.parse({
      truncated: ["device"],
      results: [
        { type: "equipment", id: ids[1], code: "pump", name: "Pump", site: ids[2], location: null },
        { type: "location", id: ids[3], code: "hall", name: "Hall", site: ids[2], location: null },
        { type: "device", id: ids[4], code: "m1", name: "Meter", site: ids[2], location: ids[3] },
        { type: "controller", id: ids[5], code: "c1", name: "Controller", site: ids[2], location: null },
      ],
    }).results;
    expect(hits.map(hitDestination)).toEqual([`/equipment/${ids[1]}`, "/monitoring/locations", "/monitoring/devices", "/monitoring/devices"]);
  });

  it("rejects resource types the shell cannot open", () => {
    expect(() => searchResult.parse({ truncated: [], results: [{ type: "user", id: ids[1], code: "u", name: "U", site: null, location: null }] })).toThrow();
  });
});
