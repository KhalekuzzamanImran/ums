"use client";

import { useMemo } from "react";
import { buildScopeTree, type Location, type ScopeNode, type Site, type Unit } from "@/app/hierarchy";
import { ApiError } from "@/lib/api/errors";
import {
  accessibleTenants, accessibleWorkspaces, locationPage, organizationPage, sitePage, unitPage,
  type AccessibleWorkspace, type Organization,
} from "@/lib/api/schemas";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const LIST = { page_size: 200 };

const isForbidden = (error: unknown) => error instanceof ApiError && error.forbidden;
const isNotFound = (error: unknown) => error instanceof ApiError && error.notFound;

/** The shape consumers read: pending, failed, or a list of organizations. */
export type OrganizationList =
  | { isPending: true; error: null; data: undefined }
  | { isPending: false; error: ApiError; data: undefined }
  | { isPending: false; error: null; data: { results: Organization[] } };

/** Convert a discovered workspace into the hierarchy records the tree builder uses. */
export function workspaceRecords(entry: AccessibleWorkspace): { units: Unit[]; sites: Site[]; locations: Location[] } {
  return {
    units: entry.units.map((u) => ({ public_id: u.id, parent: u.parent, type: "", code: u.code, name: u.name })),
    // A site whose unit is outside the accessible set is promoted to the root by the tree builder.
    sites: entry.sites.map((s) => ({ public_id: s.id, concern: s.parent ?? "", code: s.code, name: s.name })),
    locations: entry.locations.filter((l) => l.site).map((l) => ({
      public_id: l.id, site: l.site!, parent_location: l.parent, code: l.code, name: l.name, location_type: "",
    })),
  };
}

/**
 * The single site a restricted user should open by default, null when there is no single
 * choice, or undefined while unknown. Only granted sites count; a location grant's container
 * site is a candidate when it is the only one.
 */
export function defaultSite(entry: AccessibleWorkspace): string | null {
  if (entry.access === "ORGANIZATION" || entry.units.length) return null;
  return entry.sites.length === 1 ? entry.sites[0].id : null;
}

/**
 * Tenants, organizations and the accessible hierarchy for the selector.
 *
 * Prefers `auth/me/workspaces/` (UI-08), which needs no resource-view permission. The frozen
 * organization, unit, site and location lists are only requested while that route answers 404.
 */
export function useHierarchy() {
  const { selection } = useWorkspace();
  const tenants = useScopedQuery("auth/me/tenants/", accessibleTenants, { level: "none", staleTime: 5 * 60_000, retry: false });
  const discoveryUnavailable = tenants.error instanceof ApiError && tenants.error.notFound;
  const workspaces = useScopedQuery("auth/me/workspaces/", accessibleWorkspaces, { level: "tenant", staleTime: 60_000, retry: false });
  const legacy = isNotFound(workspaces.error);

  const listedOrganizations = useScopedQuery(legacy ? "organizations/" : null, organizationPage, { level: "tenant", query: LIST, staleTime: 5 * 60_000 });
  // The hierarchy is read at organization level (no site/location header) so siblings stay selectable.
  const orgOnly = { level: "organization" as const, query: LIST, staleTime: 5 * 60_000 };
  const hierarchyPath = (path: string) => (legacy && selection.organization ? path : null);
  const units = useScopedQuery(hierarchyPath("organization-units/"), unitPage, orgOnly);
  const sites = useScopedQuery(hierarchyPath("sites/"), sitePage, orgOnly);
  const locations = useScopedQuery(hierarchyPath("locations/"), locationPage, orgOnly);

  const entry = workspaces.data?.organizations.find((org) => org.id === selection.organization);

  const organizations = useMemo<OrganizationList>(() => {
    if (legacy) {
      if (listedOrganizations.data) return { isPending: false, error: null, data: listedOrganizations.data };
      if (listedOrganizations.error) return { isPending: false, error: listedOrganizations.error, data: undefined };
      return { isPending: true, error: null, data: undefined };
    }
    if (workspaces.data) {
      return { isPending: false, error: null, data: { results: workspaces.data.organizations.map((org) => ({ public_id: org.id, code: org.code, name: org.name })) } };
    }
    if (workspaces.error) return { isPending: false, error: workspaces.error, data: undefined };
    return { isPending: true, error: null, data: undefined };
  }, [legacy, listedOrganizations.data, listedOrganizations.error, workspaces.data, workspaces.error]);

  // Lists the role may not read (403) are empty: a site operator's site is promoted to the root.
  const tree = useMemo<ScopeNode[] | null>(() => {
    if (!legacy) {
      if (!entry) return null;
      const records = workspaceRecords(entry);
      return buildScopeTree(records.units, records.sites, records.locations);
    }
    const unitRows = units.data?.results ?? (isForbidden(units.error) ? [] : null);
    const locationRows = locations.data?.results ?? (isForbidden(locations.error) ? [] : null);
    return unitRows && sites.data && locationRows ? buildScopeTree(unitRows, sites.data.results, locationRows) : null;
  }, [legacy, entry, units.data, units.error, sites.data, locations.data, locations.error]);

  const preferredSite = useMemo<string | null | undefined>(() => {
    if (!legacy) return entry ? defaultSite(entry) : undefined;
    if (!sites.data) return undefined;
    const noUnits = isForbidden(units.error) || units.data?.results.length === 0;
    return noUnits && sites.data.results.length === 1 ? sites.data.results[0].public_id : null;
  }, [legacy, entry, sites.data, units.data, units.error]);

  const hierarchyError = legacy ? (units.error ?? sites.error) : (workspaces.error ?? null);
  return { tenants, discoveryUnavailable, organizations, tree, preferredSite, hierarchyError, workspaces: entry };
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
