import type { Topology } from "./topology-diagram";

/**
 * SYNTHETIC DEVELOPMENT FIXTURE — not customer data and not a real site topology.
 * Used only for component tests and development previews of the diagram.
 */
export const SYNTHETIC_TOPOLOGY: Topology = {
  nodes: [
    { id: "grid", label: "Grid incomer (synthetic)", kind: "grid", state: "energized", reading: { value: "412.5", unit: "kW" } },
    { id: "dg1", label: "Diesel genset 1 (synthetic)", kind: "diesel_generator", state: "de_energized", reading: { value: null, unit: "kW" } },
    { id: "gg1", label: "Gas genset 1 (synthetic)", kind: "gas_generator", state: "energized", reading: { value: "220.0", unit: "kW" } },
    { id: "mdb", label: "Main distribution (synthetic)", kind: "main_distribution", state: "energized" },
    { id: "f1", label: "Feeder A (synthetic)", kind: "feeder", state: "energized", reading: { value: "180.2", unit: "kW" } },
    { id: "f2", label: "Feeder B (synthetic)", kind: "feeder", state: "unknown" },
    { id: "b1", label: "Building 1 (synthetic)", kind: "building", state: "energized" },
    { id: "b2", label: "Building 2 (synthetic)", kind: "building", state: "unknown" },
  ],
  edges: [
    { id: "e1", from: "grid", to: "mdb", flow: "forward" },
    { id: "e2", from: "dg1", to: "mdb", flow: "forward" },
    { id: "e3", from: "gg1", to: "mdb", flow: "forward" },
    { id: "e4", from: "mdb", to: "f1", flow: "forward" },
    { id: "e5", from: "mdb", to: "f2", flow: "unknown" },
    { id: "e6", from: "f1", to: "b1", flow: "forward" },
    { id: "e7", from: "f2", to: "b2", flow: "unknown" },
  ],
};
