/**
 * Pure operations on a workspace definition document for the dashboard editor.
 * The backend (`save_workspace`) remains the validator of record; these helpers
 * only keep edits inside the same structural rules so users get early feedback.
 */
import type { WidgetDisplay } from "./api/schemas";
import { DEFINITION_KEYS, HISTORY_KINDS, LATEST_KINDS } from "./dashboard";
import type { DashboardGroup } from "./api/schemas";

export type Definition = Record<string, unknown> & { navigation: unknown[]; dashboards: DefinitionDashboard[] };
export type DefinitionWidget = Record<string, unknown> & {
  code: string; label: string; x: number; y: number; width: number; height: number; display?: WidgetDisplay; kind?: string;
};
export type DefinitionDashboard = { code: string; label: string; widgets: DefinitionWidget[] };
export type LayoutItem = { i: string; x: number; y: number; w: number; h: number };

export const GRID_COLUMNS = 12;
export const GRID_MAX_ROWS = 100;
const CODE = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;

export function emptyDefinition(): Definition {
  return { navigation: [], dashboards: [] };
}

export function cloneDefinition(definition: Record<string, unknown> | null | undefined): Definition {
  const copy = structuredClone(definition ?? emptyDefinition()) as Definition;
  if (!Array.isArray(copy.navigation)) copy.navigation = [];
  if (!Array.isArray(copy.dashboards)) copy.dashboards = [];
  return copy;
}

/** The editable dashboards with a given code in each definition group. */
export function editableGroups(definition: Definition, code: string) {
  return (Object.entries(DEFINITION_KEYS) as [DashboardGroup, string][]).flatMap(([group, key]) => {
    const list = definition[key];
    if (!Array.isArray(list)) return [];
    const dashboard = (list as DefinitionDashboard[]).find((item) => item.code === code);
    return dashboard ? [{ group, key, dashboard }] : [];
  });
}

function dashboardIn(definition: Definition, key: string, code: string) {
  const list = definition[key] as DefinitionDashboard[] | undefined;
  const dashboard = list?.find((item) => item.code === code);
  if (!dashboard) throw new Error(`Dashboard ${code} is not in ${key}.`);
  return dashboard;
}

export function toLayout(widgets: DefinitionWidget[]): LayoutItem[] {
  return widgets.map((widget) => ({ i: widget.code, x: widget.x, y: widget.y, w: widget.width, h: widget.height }));
}

/** Validate a layout against the backend grid rules (12 columns, 100 rows, no overlap). */
export function layoutProblem(layout: LayoutItem[]): string | null {
  const occupied = new Set<string>();
  for (const item of layout) {
    if (![item.x, item.y, item.w, item.h].every(Number.isInteger) || item.x < 0 || item.y < 0 || item.w < 1 || item.h < 1
      || item.x + item.w > GRID_COLUMNS || item.y + item.h > GRID_MAX_ROWS) return `Widget ${item.i} is outside the grid.`;
    for (let x = item.x; x < item.x + item.w; x += 1) for (let y = item.y; y < item.y + item.h; y += 1) {
      const cell = `${x}:${y}`;
      if (occupied.has(cell)) return `Widget ${item.i} overlaps another widget.`;
      occupied.add(cell);
    }
  }
  return null;
}

export function applyLayout(definition: Definition, key: string, code: string, layout: LayoutItem[]): Definition {
  const next = cloneDefinition(definition);
  const dashboard = dashboardIn(next, key, code);
  const positions = new Map(layout.map((item) => [item.i, item]));
  dashboard.widgets = dashboard.widgets.map((widget) => {
    const item = positions.get(widget.code);
    return item ? { ...widget, x: item.x, y: item.y, width: item.w, height: item.h } : widget;
  });
  return next;
}

export function removeWidget(definition: Definition, key: string, code: string, widget: string): Definition {
  const next = cloneDefinition(definition);
  const dashboard = dashboardIn(next, key, code);
  dashboard.widgets = dashboard.widgets.filter((item) => item.code !== widget);
  return next;
}

/** Display hints are omitted entirely when empty (the backend rejects an empty object). */
export function cleanDisplay(display: WidgetDisplay | undefined): WidgetDisplay | undefined {
  if (!display) return undefined;
  const out: WidgetDisplay = {};
  if (display.refresh_seconds !== undefined) out.refresh_seconds = display.refresh_seconds;
  if (display.time_range_hours !== undefined) out.time_range_hours = display.time_range_hours;
  if (display.decimals !== undefined) out.decimals = display.decimals;
  if (display.format !== undefined) out.format = display.format;
  if (display.thresholds?.length) out.thresholds = display.thresholds.map(({ value, level }) => ({ value, level }));
  return Object.keys(out).length ? out : undefined;
}

export function updateWidget(definition: Definition, key: string, code: string, widget: string,
  changes: { label?: string; kind?: string; display?: WidgetDisplay }): Definition {
  const next = cloneDefinition(definition);
  const dashboard = dashboardIn(next, key, code);
  dashboard.widgets = dashboard.widgets.map((item) => {
    if (item.code !== widget) return item;
    const updated: DefinitionWidget = { ...item };
    if (changes.label !== undefined) updated.label = changes.label.trim();
    if (changes.kind !== undefined) updated.kind = changes.kind;
    if ("display" in changes) {
      const display = cleanDisplay(changes.display);
      if (display) updated.display = display; else delete updated.display;
    }
    return updated;
  });
  return next;
}

/** Kinds a widget may switch to without changing its binding semantics. */
export function compatibleKinds(group: DashboardGroup, kind: string): string[] {
  if (group === "dashboards" && (LATEST_KINDS.has(kind) || HISTORY_KINDS.has(kind))) return [...LATEST_KINDS, ...HISTORY_KINDS];
  return [kind];
}

export function uniqueCode(base: string, taken: Iterable<string>) {
  const used = new Set(taken);
  let stem = base.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "").replace(/^[^a-z]+/, "") || "widget";
  stem = stem.slice(0, 90);
  if (!used.has(stem) && CODE.test(stem)) return stem;
  for (let index = 2; ; index += 1) {
    const candidate = `${stem}_${index}`;
    if (!used.has(candidate)) return candidate;
  }
}

/** Device/measurement bindings already validated in this organization's live-monitoring dashboards. */
export function existingBindings(definition: Definition) {
  const seen = new Map<string, { device: string; metric: string; label: string }>();
  for (const dashboard of definition.dashboards) for (const widget of dashboard.widgets) {
    const device = widget.device, metric = widget.metric;
    if (typeof device !== "string" || typeof metric !== "string") continue;
    const key = `${device}:${metric}`;
    if (!seen.has(key)) seen.set(key, { device, metric, label: widget.label });
  }
  return [...seen.values()];
}

/** Place a new widget below the existing ones; fails when the grid has no room. */
export function addWidget(definition: Definition, code: string, input: {
  label: string; kind: string; device: string; metric: string; width?: number; height?: number;
}): { definition: Definition; widget: string } {
  if (!LATEST_KINDS.has(input.kind) && !HISTORY_KINDS.has(input.kind)) throw new Error("Unsupported widget kind for a new widget.");
  const next = cloneDefinition(definition);
  const dashboard = dashboardIn(next, "dashboards", code);
  const width = input.width ?? (HISTORY_KINDS.has(input.kind) ? 6 : 3);
  const height = input.height ?? (HISTORY_KINDS.has(input.kind) ? 4 : 2);
  const y = dashboard.widgets.reduce((bottom, widget) => Math.max(bottom, widget.y + widget.height), 0);
  if (y + height > GRID_MAX_ROWS) throw new Error("The dashboard grid is full.");
  if (dashboard.widgets.length >= 30) throw new Error("A dashboard can contain at most 30 widgets.");
  const widget = uniqueCode(input.label, dashboard.widgets.map((item) => item.code));
  dashboard.widgets.push({ code: widget, label: input.label.trim(), kind: input.kind, device: input.device, metric: input.metric,
    x: 0, y, width, height });
  return { definition: next, widget };
}

/** True when the widget's definition (ignoring position) equals the published one, so live data applies. */
export function matchesPublished(widget: DefinitionWidget, published: DefinitionWidget | undefined) {
  if (!published) return false;
  const position = new Set(["x", "y", "width", "height"]);
  const strip = (item: DefinitionWidget) => Object.fromEntries(Object.entries(item).filter(([key]) => !position.has(key)));
  return JSON.stringify(strip(widget)) === JSON.stringify(strip(published));
}

export function sameDefinition(a: unknown, b: unknown) {
  return JSON.stringify(a) === JSON.stringify(b);
}
