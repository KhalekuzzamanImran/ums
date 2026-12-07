// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ElectricalPage from "@/app/(platform)/electrical/page";
import { edgeAnimates, topologyLevels } from "@/components/electrical/topology-diagram";
import { electricalTopology, toDiagram } from "@/lib/electrical";
import { IDS, mockApi, renderWithProviders, route, selectWorkspace } from "@/test/harness";

vi.mock("next/navigation", () => ({ usePathname: () => "/electrical", useRouter: () => ({ push: vi.fn() }) }));

const id = (n: number) => `a0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const node = (n: number, code: string, kind: string, extra: Record<string, unknown> = {}) => ({
  id: id(n), code, name: code.toUpperCase(), kind, location: null, device: null,
  state: "unknown", state_status: "NOT_CONFIGURED", state_observed_at: null,
  reading: { value: null, unit: null, observed_at: null, status: "NOT_CONFIGURED" }, ...extra,
});
// Synthetic: two sources, a transformer, a board and two loads at different depths.
const body = electricalTopology.parse({
  site: { id: IDS.site, code: "F1", name: "Factory One" }, configured: true,
  nodes: [
    node(1, "grid", "GRID", { state: "energized", state_status: "OK" }),
    node(2, "pv", "SOLAR"),
    node(3, "tx", "TRANSFORMER", { state: "energized", state_status: "OK",
      reading: { value: 412.5, unit: "kW", observed_at: "2026-12-07T10:00:00Z", status: "OK" } }),
    node(4, "board", "DISTRIBUTION_BOARD", { reading: { value: null, unit: "kW", observed_at: null, status: "NOT_AUTHORIZED" } }),
    node(5, "press", "LOAD"),
    node(6, "lights", "LOAD"),
  ],
  connections: [
    { id: id(11), upstream: id(1), downstream: id(3) },
    { id: id(12), upstream: id(3), downstream: id(4) },
    { id: id(13), upstream: id(2), downstream: id(4) },
    { id: id(14), upstream: id(4), downstream: id(5) },
    { id: id(15), upstream: id(3), downstream: id(6) },
  ],
});

describe("electrical topology adapter and layout (UI-13)", () => {
  const diagram = toDiagram(body);
  it("lays rows out from configured connections, not from a fixed per-kind template", () => {
    const depth = topologyLevels(diagram);
    expect([1, 2, 3, 4, 5, 6].map((n) => depth.get(id(n)))).toEqual([0, 0, 1, 2, 3, 2]);
  });

  it("keeps unknown and unauthorized values explicit and never invents readings", () => {
    const byId = new Map(diagram.nodes.map((n) => [n.id, n]));
    expect(byId.get(id(3))?.reading).toEqual({ value: "412.5", unit: "kW", observed_at: "2026-12-07T10:00:00Z", status: "OK" });
    expect(byId.get(id(4))?.reading).toEqual({ value: null, unit: "kW", status: "NOT_AUTHORIZED" });
    expect(byId.get(id(5))?.reading).toBeUndefined();
    expect(byId.get(id(5))?.state).toBe("unknown");
  });

  it("animates flow only below an energized upstream node", () => {
    const nodes = new Map(diagram.nodes.map((n) => [n.id, n]));
    const animated = diagram.edges.filter((edge) => edgeAnimates(edge, nodes)).map((edge) => edge.id);
    expect(animated).toEqual([id(11), id(12), id(15)]);
  });

  it("survives a cyclic document without looping", () => {
    const cyclic = { ...diagram, edges: [...diagram.edges, { id: "x", from: id(5), to: id(1), flow: "forward" as const }] };
    expect(topologyLevels(cyclic).size).toBe(6);
  });
});

describe("electrical page", () => {
  beforeEach(() => window.sessionStorage.clear());

  it("asks for a site at organization level and requests nothing", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    const api = mockApi();
    renderWithProviders(<ElectricalPage />);
    expect(await screen.findByText("Select a site")).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path === "electrical/topology/")).toEqual([]);
  });

  it("draws the configured topology for the selected site", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA, site: IDS.site });
    mockApi(route("GET", "electrical/topology/", (call) => {
      expect(call.headers.get("X-Site-ID")).toBe(IDS.site);
      return { body };
    }));
    renderWithProviders(<ElectricalPage />);
    expect(await screen.findByRole("group", { name: "Electrical distribution diagram" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^TX, Transformer, Energized/ })).toBeInTheDocument();
    expect(screen.getByText("Not authorized")).toBeInTheDocument();
    expect(screen.queryByText(/Synthetic development fixture/)).toBeNull();
  });

  it("says when nothing is configured and never shows the synthetic fixture as data", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA, site: IDS.site });
    mockApi(route("GET", "electrical/topology/", () => ({ body: { ...body, configured: false, nodes: [], connections: [] } })));
    renderWithProviders(<ElectricalPage />);
    expect(await screen.findByText("No topology configured for this site")).toBeInTheDocument();
  });

  it("reports a forbidden topology as access denied", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA, site: IDS.site });
    mockApi(route("GET", "electrical/topology/", () => ({ status: 403, body: { error: { details: { detail: "denied" } } } })));
    renderWithProviders(<ElectricalPage />);
    expect(await screen.findByText("Access denied")).toBeInTheDocument();
  });
});
