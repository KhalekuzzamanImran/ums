"use client";

import { useMemo } from "react";
import { buildScopeTree, type ScopeNode } from "@/app/hierarchy";
import { ApiError } from "@/lib/api/errors";
import { accessibleTenants, locationPage, organizationPage, sitePage, unitPage } from "@/lib/api/schemas";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const LIST = { page_size: 200 };

const isForbidden = (error: unknown) => error instanceof ApiError && error.forbidden;

/** Tenants, organizations and the readable organization hierarchy for the selector. */

export function useHierarchy() {
  const { selection } = useWorkspace();
  const tenants = useScopedQuery("auth/me/tenants/", accessibleTenants, { level: "none", staleTime: 5 * 60_000, retry: false });
  const discoveryUnavailable = tenants.error instanceof ApiError && tenants.error.notFound;
  const organizations = useScopedQuery("organizations/", organizationPage, { level: "tenant", query: LIST, staleTime: 5 * 60_000 });
  // The hierarchy is read at organization level (no site/location header) so siblings stay selectable.
  const orgOnly = { level: "organization" as const, query: LIST, staleTime: 5 * 60_000 };
  const units = useScopedQuery(selection.organization ? "organization-units/" : null, unitPage, orgOnly);
  const sites = useScopedQuery(selection.organization ? "sites/" : null, sitePage, orgOnly);
  const locations = useScopedQuery(selection.organization ? "locations/" : null, locationPage, orgOnly);

  // Lists the role may not read (403) are empty: a site operator's site is promoted to the root.
  const tree = useMemo<ScopeNode[] | null>(() => {
    const unitRows = units.data?.results ?? (isForbidden(units.error) ? [] : null);
    const locationRows = locations.data?.results ?? (isForbidden(locations.error) ? [] : null);
    return unitRows && sites.data && locationRows ? buildScopeTree(unitRows, sites.data.results, locationRows) : null;
  }, [units.data, units.error, sites.data, locations.data, locations.error]);

  return { tenants, discoveryUnavailable, organizations, units, sites, locations, tree };
}

/** Find the labels from the root to the selected node (for breadcrumbs and titles). */
export function pathTo(nodes: ScopeNode[], match: (node: ScopeNode) => boolean): ScopeNode[] {
  for (const node of nodes) {
    if (match(node)) return [node];
    const below = pathTo(node.children, match);
    if (below.length) return [node, ...below];
  }
  return [];
}
