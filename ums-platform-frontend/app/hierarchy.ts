import { z } from "zod";

// Contracts for the frozen v1 hierarchy endpoints (paginated DRF lists).
const page = <T extends z.ZodType>(item: T) => z.object({ results: z.array(item), next: z.string().nullable() });

export const organizationPage = page(z.object({ public_id: z.uuid(), code: z.string(), name: z.string() }));
export const unitPage = page(z.object({
  public_id: z.uuid(), parent: z.uuid().nullable(), type: z.string(), code: z.string(), name: z.string(),
}));
export const sitePage = page(z.object({
  public_id: z.uuid(), concern: z.uuid(), code: z.string(), name: z.string(),
}));
export const locationPage = page(z.object({
  public_id: z.uuid(), site: z.uuid(), parent_location: z.uuid().nullable(),
  code: z.string(), name: z.string(), location_type: z.string(),
}));

export type Unit = z.infer<typeof unitPage>["results"][number];
export type Site = z.infer<typeof sitePage>["results"][number];
export type Location = z.infer<typeof locationPage>["results"][number];

export type ScopeNode = {
  id: string;
  kind: "unit" | "site" | "location";
  label: string;
  detail: string;
  site?: string;
  location?: string;
  children: ScopeNode[];
};

/**
 * Arrange the readable hierarchy as group → concern → site → nested locations.
 * Only records the backend returned are shown; a child whose parent is not readable
 * is promoted to the top level instead of being dropped, and cycles are ignored.
 */
export function buildScopeTree(units: Unit[], sites: Site[], locations: Location[]): ScopeNode[] {
  const unitNodes = new Map(units.map((unit) => [unit.public_id, {
    id: unit.public_id, kind: "unit" as const, label: unit.name, detail: unit.type, children: [] as ScopeNode[],
  }]));
  const siteNodes = new Map(sites.map((site) => [site.public_id, {
    id: site.public_id, kind: "site" as const, label: site.name, detail: site.code, site: site.public_id,
    children: [] as ScopeNode[],
  }]));
  const locationNodes = new Map(locations.map((location) => [location.public_id, {
    id: location.public_id, kind: "location" as const, label: location.name, detail: location.location_type,
    site: location.site, location: location.public_id, children: [] as ScopeNode[],
  }]));
  const roots: ScopeNode[] = [];
  const attach = (parent: ScopeNode | undefined, node: ScopeNode) => (parent ? parent.children : roots).push(node);

  for (const unit of units) {
    const parent = unit.parent && unit.parent !== unit.public_id ? unitNodes.get(unit.parent) : undefined;
    attach(createsCycle(unit.public_id, unit.parent, (id) => units.find((u) => u.public_id === id)?.parent ?? null)
      ? undefined : parent, unitNodes.get(unit.public_id)!);
  }
  for (const site of sites) attach(unitNodes.get(site.concern), siteNodes.get(site.public_id)!);
  for (const location of locations) {
    const parent = location.parent_location
      && !createsCycle(location.public_id, location.parent_location,
        (id) => locations.find((l) => l.public_id === id)?.parent_location ?? null)
      ? locationNodes.get(location.parent_location)
      : undefined;
    // A location without a readable parent location belongs directly under its site.
    attach(parent ?? siteNodes.get(location.site), locationNodes.get(location.public_id)!);
  }
  return roots;
}

function createsCycle(start: string, parent: string | null, parentOf: (id: string) => string | null) {
  const seen = new Set([start]);
  for (let current = parent; current; current = parentOf(current)) {
    if (seen.has(current)) return true;
    seen.add(current);
  }
  return false;
}

/** Headers that narrow backend reads to the selected scope. */
export function scopeHeaders(scope: { tenant: string; organization: string; site?: string; location?: string }) {
  const headers: Record<string, string> = { "X-Tenant-ID": scope.tenant, "X-Organization-ID": scope.organization };
  if (scope.site) headers["X-Site-ID"] = scope.site;
  if (scope.site && scope.location) headers["X-Location-ID"] = scope.location;
  return headers;
}
