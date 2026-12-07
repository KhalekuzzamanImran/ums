import { z } from "zod";
import type { Topology } from "@/components/electrical/topology-diagram";

const status = z.enum(["OK", "NOT_CONFIGURED", "NOT_AUTHORIZED", "NO_DATA", "NOT_GOOD_QUALITY", "UNMAPPED_VALUE"]);

/** `GET electrical/topology/` (backend v1.20.0-rc.1, UI-13). */
export const electricalTopology = z.object({
  site: z.object({ id: z.uuid(), code: z.string(), name: z.string() }),
  configured: z.boolean(),
  nodes: z.array(z.object({
    id: z.uuid(), code: z.string(), name: z.string(),
    kind: z.enum(["GRID", "GENERATOR", "SOLAR", "STORAGE", "TRANSFORMER", "MAIN_DISTRIBUTION", "DISTRIBUTION_BOARD", "FEEDER", "BUILDING", "LOAD"]),
    location: z.uuid().nullable(), device: z.uuid().nullable(),
    state: z.enum(["energized", "de_energized", "unknown"]), state_status: status, state_observed_at: z.string().nullable(),
    reading: z.object({ value: z.number().nullable(), unit: z.string().nullable(), observed_at: z.string().nullable(), status: status.exclude(["UNMAPPED_VALUE"]) }),
  })).max(200),
  connections: z.array(z.object({ id: z.uuid(), upstream: z.uuid(), downstream: z.uuid() })).max(400),
});
export type ElectricalTopology = z.infer<typeof electricalTopology>;

/**
 * Map the configured topology onto the diagram. Every connection carries its configured
 * direction; the diagram animates it only while the upstream node is reported energized.
 * Nodes without a configured power measurement show their state only.
 */
export function toDiagram(body: ElectricalTopology): Topology {
  return {
    nodes: body.nodes.map((node) => ({
      id: node.id, label: node.name, kind: node.kind.toLowerCase() as Topology["nodes"][number]["kind"],
      state: node.state, stateStatus: node.state_status,
      ...(node.reading.status === "NOT_CONFIGURED" ? {} : {
        reading: {
          value: node.reading.value === null ? null : String(node.reading.value), unit: node.reading.unit ?? "",
          ...(node.reading.observed_at ? { observed_at: node.reading.observed_at } : {}), status: node.reading.status,
        },
      }),
    })),
    edges: body.connections.map((connection) => ({ id: connection.id, from: connection.upstream, to: connection.downstream, flow: "forward" as const })),
  };
}
