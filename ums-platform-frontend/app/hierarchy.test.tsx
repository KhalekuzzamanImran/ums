import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { buildScopeTree, scopeHeaders } from "./hierarchy";
import { renderWidget } from "./widgets";

// Synthetic fixtures for isolated tests only; identifiers are random UUID literals.
const group = "00000000-0000-4000-8000-000000000001";
const concern = "00000000-0000-4000-8000-000000000002";
const site = "00000000-0000-4000-8000-000000000003";
const building = "00000000-0000-4000-8000-000000000004";
const floor = "00000000-0000-4000-8000-000000000005";
const orphan = "00000000-0000-4000-8000-000000000006";

describe("workspace hierarchy", () => {
  it("nests group, concern, site, building and floor", () => {
    const tree = buildScopeTree(
      [{ public_id: group, parent: null, type: "GROUP", code: "G", name: "Group" },
        { public_id: concern, parent: group, type: "CONCERN", code: "C", name: "Concern" }],
      [{ public_id: site, concern, code: "F1", name: "Factory" }],
      [{ public_id: floor, site, parent_location: building, code: "L1", name: "Floor 1", location_type: "floor" },
        { public_id: building, site, parent_location: null, code: "B", name: "Building", location_type: "building" }],
    );
    const path = tree[0].children[0].children[0].children[0].children[0];
    expect(path).toMatchObject({ kind: "location", label: "Floor 1", site, location: floor });
  });

  it("promotes records whose parent is not readable instead of dropping them", () => {
    const tree = buildScopeTree(
      [{ public_id: concern, parent: group, type: "CONCERN", code: "C", name: "Concern" }],
      [{ public_id: orphan, concern: group, code: "X", name: "Restricted site" }],
      [],
    );
    expect(tree.map((node) => node.label).sort()).toEqual(["Concern", "Restricted site"]);
  });

  it("ignores location cycles", () => {
    const tree = buildScopeTree([], [{ public_id: site, concern, code: "S", name: "Site" }], [
      { public_id: building, site, parent_location: floor, code: "B", name: "B", location_type: "building" },
      { public_id: floor, site, parent_location: building, code: "F", name: "F", location_type: "floor" },
    ]);
    expect(tree[0].children.length).toBe(2);
  });

  it("only sends a location header together with its site", () => {
    expect(scopeHeaders({ tenant: group, organization: concern, location: floor })).not.toHaveProperty("X-Location-ID");
    expect(scopeHeaders({ tenant: group, organization: concern, site, location: floor })["X-Location-ID"]).toBe(floor);
  });
});

describe("widget rendering", () => {
  const html = (kind: string, payload: unknown) => renderToStaticMarkup(<>{renderWidget(kind, payload)}</>);

  it("never shows missing values as zero", () => {
    const missing = html("consumption", { quantity: null, unit: "kWh", completeness: "MISSING" });
    expect(missing).toContain("No data available");
    expect(missing).not.toMatch(/>0</);
    expect(missing).toContain("missing");
  });

  it("renders values with their unit and partial completeness", () => {
    const result = html("intensity", { value: "8.000", unit: "kWh/kg", completeness: "PARTIAL" });
    expect(result).toContain("8.000");
    expect(result).toContain("partial");
  });

  it("handles unknown kinds and unexpected payloads safely", () => {
    expect(html("future_kind", {})).toContain("not supported");
    expect(html("__proto__", {})).toContain("not supported");
    expect(html("consumption", { quantity: 5 })).toContain("unexpected format");
  });
});
