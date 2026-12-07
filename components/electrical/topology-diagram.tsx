"use client";

import { Factory, Flame, Fuel, Maximize, Minus, Plus, Power, Zap } from "lucide-react";
import { useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type WheelEvent } from "react";
import { z } from "zod";
import { Badge, StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatValue, humanize } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * Configured electrical topology. Connectivity and flow direction come only from
 * this configuration and from explicit operating states; nothing is inferred
 * from unrelated meter values.
 */
export const topologySchema = z.object({
  nodes: z.array(z.object({
    id: z.string().min(1), label: z.string().min(1),
    kind: z.enum(["grid", "diesel_generator", "gas_generator", "main_distribution", "feeder", "building", "load"]),
    state: z.enum(["energized", "de_energized", "unknown"]),
    reading: z.object({ value: z.string().nullable(), unit: z.string(), observed_at: z.string().optional() }).optional(),
  })).max(200),
  edges: z.array(z.object({
    id: z.string().min(1), from: z.string(), to: z.string(),
    flow: z.enum(["forward", "reverse", "none", "unknown"]),
  })).max(400),
});
export type Topology = z.infer<typeof topologySchema>;
type Node = Topology["nodes"][number];

const LEVEL: Record<Node["kind"], number> = { grid: 0, diesel_generator: 0, gas_generator: 0, main_distribution: 1, feeder: 2, building: 3, load: 4 };
const SOURCE = new Set(["grid", "diesel_generator", "gas_generator"]);
const ICON = { grid: Zap, diesel_generator: Fuel, gas_generator: Flame, main_distribution: Power, feeder: Power, building: Factory, load: Power };
const W = 150, H = 52, GAP_X = 30, GAP_Y = 70;

export function layoutTopology(topology: Topology) {
  const levels = new Map<number, Node[]>();
  for (const node of topology.nodes) levels.set(LEVEL[node.kind], [...(levels.get(LEVEL[node.kind]) ?? []), node]);
  const widest = Math.max(1, ...[...levels.values()].map((row) => row.length));
  const width = widest * (W + GAP_X) + GAP_X;
  const positions = new Map<string, { x: number; y: number }>();
  [...levels.entries()].sort(([a], [b]) => a - b).forEach(([, row], rowIndex) => {
    const span = row.length * (W + GAP_X) - GAP_X;
    row.forEach((node, index) => positions.set(node.id, { x: (width - span) / 2 + index * (W + GAP_X), y: GAP_X + rowIndex * (H + GAP_Y) }));
  });
  const height = GAP_X * 2 + levels.size * (H + GAP_Y) - GAP_Y;
  return { positions, width, height };
}

/** An edge shows moving particles only when its configured flow is known and its upstream end is energized. */
export function edgeAnimates(edge: Topology["edges"][number], nodes: Map<string, Node>) {
  if (edge.flow !== "forward" && edge.flow !== "reverse") return false;
  const upstream = nodes.get(edge.flow === "forward" ? edge.from : edge.to);
  const downstream = nodes.get(edge.flow === "forward" ? edge.to : edge.from);
  return upstream?.state === "energized" && downstream?.state !== "de_energized";
}

const stateTone = (state: Node["state"]) => (state === "energized" ? "success" : state === "de_energized" ? "neutral" : "warning");

export function TopologyDiagram({ topology, updatedAt }: { topology: Topology; updatedAt?: number }) {
  const { positions, width, height } = useMemo(() => layoutTopology(topology), [topology]);
  const nodes = useMemo(() => new Map(topology.nodes.map((node) => [node.id, node])), [topology]);
  const [view, setView] = useState({ x: 0, y: 0, w: width, h: height });
  const [selected, setSelected] = useState<string | null>(null);
  const [hiddenKinds, setHiddenKinds] = useState<Set<string>>(new Set());
  const drag = useRef<{ x: number; y: number; view: typeof view } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const reduceMotion = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const visible = (node: Node | undefined) => !!node && !hiddenKinds.has(SOURCE.has(node.kind) ? node.kind : node.kind);
  const zoom = (factor: number) => setView((v) => {
    const w = Math.min(width * 3, Math.max(width / 6, v.w * factor)), h = (w / v.w) * v.h;
    return { x: v.x + (v.w - w) / 2, y: v.y + (v.h - h) / 2, w, h };
  });
  const fit = () => setView({ x: 0, y: 0, w: width, h: height });
  const onWheel = (event: WheelEvent) => { event.preventDefault(); zoom(event.deltaY > 0 ? 1.15 : 0.87); };
  const onDown = (event: ReactPointerEvent) => {
    if ((event.target as Element).closest("[data-node]")) return;
    drag.current = { x: event.clientX, y: event.clientY, view };
    (event.target as Element).setPointerCapture?.(event.pointerId);
  };
  const onMove = (event: ReactPointerEvent) => {
    if (!drag.current || !svg.current) return;
    const scale = drag.current.view.w / svg.current.clientWidth;
    setView({ ...drag.current.view, x: drag.current.view.x - (event.clientX - drag.current.x) * scale, y: drag.current.view.y - (event.clientY - drag.current.y) * scale });
  };
  const toggleKind = (kind: string) => setHiddenKinds((current) => { const next = new Set(current); if (next.has(kind)) next.delete(kind); else next.add(kind); return next; });
  const detail = selected ? nodes.get(selected) : undefined;
  const kinds = [...new Set(topology.nodes.map((n) => n.kind))];

  return <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_18rem]">
    <div className="rounded-lg border border-border bg-surface shadow-card">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-border p-2">
        <span className="px-1 text-xs font-medium text-muted-foreground">Show</span>
        {kinds.map((kind) => <button key={kind} type="button" aria-pressed={!hiddenKinds.has(kind)} onClick={() => toggleKind(kind)}
          className={cn("rounded-full border px-2.5 py-0.5 text-[11px] font-medium", hiddenKinds.has(kind) ? "border-border text-subtle-foreground line-through" : "border-primary/30 bg-primary-soft text-primary")}>
          {humanize(kind)}</button>)}
        <div className="ml-auto flex gap-1">
          <Button size="icon-sm" variant="outline" aria-label="Zoom in" onClick={() => zoom(0.8)}><Plus /></Button>
          <Button size="icon-sm" variant="outline" aria-label="Zoom out" onClick={() => zoom(1.25)}><Minus /></Button>
          <Button size="icon-sm" variant="outline" aria-label="Fit to view" onClick={fit}><Maximize /></Button>
        </div>
      </div>
      <svg ref={svg} role="group" aria-label="Electrical distribution diagram" viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`}
        className="h-[28rem] w-full touch-none select-none" onWheel={onWheel} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => { drag.current = null; }}>
        <defs><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0,0 L8,4 L0,8 z" className="fill-border-strong" /></marker></defs>
        {topology.edges.map((edge) => {
          const a = positions.get(edge.from), b = positions.get(edge.to);
          if (!a || !b || !visible(nodes.get(edge.from)) || !visible(nodes.get(edge.to))) return null;
          const d = `M${a.x + W / 2},${a.y + H} C${a.x + W / 2},${a.y + H + GAP_Y / 2} ${b.x + W / 2},${b.y - GAP_Y / 2} ${b.x + W / 2},${b.y}`;
          const animate = edgeAnimates(edge, nodes);
          return <g key={edge.id} data-edge={edge.id} data-animated={animate}>
            <path d={d} fill="none" strokeWidth={animate ? 2.5 : 1.5}
              className={animate ? "stroke-success" : edge.flow === "unknown" ? "stroke-warning" : "stroke-border-strong"}
              strokeDasharray={edge.flow === "unknown" ? "4 4" : undefined}
              markerEnd={edge.flow === "forward" ? "url(#arrow)" : undefined} markerStart={edge.flow === "reverse" ? "url(#arrow)" : undefined} />
            {animate && !reduceMotion && [0, 0.5].map((offset) => <circle key={offset} r="3" className="fill-success">
              <animateMotion dur="2.4s" repeatCount="indefinite" begin={`${offset * 2.4}s`} path={d}
                keyPoints={edge.flow === "reverse" ? "1;0" : "0;1"} keyTimes="0;1" calcMode="linear" /></circle>)}
          </g>;
        })}
        {topology.nodes.map((node) => {
          const p = positions.get(node.id);
          if (!p || !visible(node)) return null;
          const Icon = ICON[node.kind];
          const value = node.reading ? formatValue(node.reading.value, node.reading.unit) : null;
          return <g key={node.id} data-node={node.id} transform={`translate(${p.x},${p.y})`} role="button" tabIndex={0}
            aria-label={`${node.label}, ${humanize(node.kind)}, ${humanize(node.state)}${value ? `, ${value}` : ""}`} aria-pressed={selected === node.id}
            onClick={() => setSelected(node.id)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelected(node.id); } }}
            className="cursor-pointer outline-none [&:focus-visible>rect]:stroke-ring [&:focus-visible>rect]:stroke-2">
            <rect width={W} height={H} rx="8" className={cn("fill-surface stroke-border", selected === node.id && "stroke-primary stroke-2")} />
            <rect width="4" height={H} rx="2" className={node.state === "energized" ? "fill-success" : node.state === "unknown" ? "fill-warning" : "fill-border-strong"} />
            <foreignObject x="10" y="6" width={W - 16} height={H - 12}>
              <div className="flex h-full items-center gap-2 text-foreground">
                <Icon className="size-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 leading-tight"><p className="truncate text-[11px] font-semibold">{node.label}</p>
                  <p className="truncate text-[10px] text-muted-foreground">{value ?? (node.reading ? "No data" : humanize(node.state))}</p></div>
              </div>
            </foreignObject>
          </g>;
        })}
      </svg>
      <div className="flex flex-wrap items-center gap-3 border-t border-border px-3 py-2 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1"><StatusDot tone="success" />Energized, flow configured</span>
        <span className="flex items-center gap-1"><StatusDot tone="warning" />Unknown state or flow</span>
        <span className="flex items-center gap-1"><StatusDot />De-energized</span>
        {updatedAt ? <span className="ml-auto">Updated {formatDateTime(updatedAt)}</span> : null}
      </div>
    </div>
    <aside aria-live="polite" className="rounded-lg border border-border bg-surface p-4 shadow-card">
      {detail ? <div className="space-y-3">
        <div><p className="text-sm font-semibold">{detail.label}</p><p className="text-xs text-muted-foreground">{humanize(detail.kind)}</p></div>
        <Badge tone={stateTone(detail.state)}>{humanize(detail.state)}</Badge>
        {detail.reading && <div><p className="tabular text-2xl font-semibold">{formatValue(detail.reading.value, detail.reading.unit) ?? "No data"}</p>
          {detail.reading.observed_at && <p className="text-xs text-muted-foreground">Observed {formatDateTime(detail.reading.observed_at)}</p>}</div>}
        <div><p className="text-xs font-medium">Connections</p><ul className="mt-1 space-y-1 text-xs text-muted-foreground">
          {topology.edges.filter((e) => e.from === detail.id || e.to === detail.id).map((e) => <li key={e.id}>
            {nodes.get(e.from === detail.id ? e.to : e.from)?.label} · {e.from === detail.id ? "downstream" : "upstream"} · flow {humanize(e.flow)}</li>)}</ul></div>
      </div> : <p className="text-sm text-muted-foreground">Select a source, feeder or load to see its details. Use Tab to move between elements.</p>}
    </aside>
  </div>;
}
