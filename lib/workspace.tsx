"use client";

import { useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode,
} from "react";
import type { z } from "zod";
import { apiGet, scopeHeaders, type Level, type Query } from "./api/client";
import { ApiError } from "./api/errors";
import { isForeignScope, resourceKey, type Scope } from "./api/keys";
import type { Identity } from "./api/schemas";
import { periodFor, presetHours, type Period, type RangePreset } from "./range";

export type Selection = { tenant?: string; organization?: string; site?: string; location?: string };

type WorkspaceContext = {
  identity: Identity;
  scope: Scope;
  selection: Selection;
  select: (next: Selection) => void;
  range: RangePreset;
  setRange: (range: RangePreset) => void;
  period: Period;
};

const Context = createContext<WorkspaceContext | null>(null);
const storageKey = (identity: string) => `ums.workspace.${identity}`;

/** Only well-formed identifiers are restored; the backend still authorizes every one. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function sanitizeSelection(value: unknown): Selection {
  if (!value || typeof value !== "object") return {};
  const source = value as Record<string, unknown>;
  const out: Selection = {};
  for (const key of ["tenant", "organization", "site", "location"] as const) {
    const item = source[key];
    if (typeof item === "string" && UUID.test(item)) out[key] = item;
  }
  // A narrower level is meaningless without its parents.
  if (!out.tenant) return {};
  if (!out.organization) return { tenant: out.tenant };
  if (!out.site) return { tenant: out.tenant, organization: out.organization };
  return out;
}

export function WorkspaceProvider({ identity, children }: { identity: Identity; children: ReactNode }) {
  const queryClient = useQueryClient();
  const [selection, setSelection] = useState<Selection>(() => {
    if (typeof window === "undefined") return {};
    try {
      return sanitizeSelection(JSON.parse(window.sessionStorage.getItem(storageKey(identity.public_id)) ?? "null"));
    } catch {
      return {};
    }
  });
  const [range, setRange] = useState<RangePreset>("24h");
  const [tick, setTick] = useState(() => Date.now());

  // Re-anchor the period on the hour boundary every five minutes; values are not animated.
  useEffect(() => {
    const timer = window.setInterval(() => setTick(Date.now()), 5 * 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const hours = presetHours(range);
  const hourBucket = Math.floor(tick / 3_600_000);
  const period = useMemo(() => periodFor(hours, hourBucket * 3_600_000), [hours, hourBucket]);

  const scope = useMemo<Scope>(() => ({ identity: identity.public_id, ...selection }), [identity.public_id, selection]);
  const previousTenant = useRef(selection.tenant);

  const select = useCallback((next: Selection) => {
    const clean = sanitizeSelection(next);
    setSelection(clean);
    window.sessionStorage.setItem(storageKey(identity.public_id), JSON.stringify(clean));
  }, [identity.public_id]);

  // Context change: cancel obsolete in-flight reads; drop every other tenant's cache entirely.
  useEffect(() => {
    const foreign = { predicate: (query: { queryKey: readonly unknown[] }) => isForeignScope(query.queryKey, scope) };
    void queryClient.cancelQueries(foreign);
    if (previousTenant.current !== selection.tenant) {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] === "ums" && query.queryKey[1] === identity.public_id
        && query.queryKey[2] !== (selection.tenant ?? "-") });
      previousTenant.current = selection.tenant;
    }
  }, [scope, selection.tenant, identity.public_id, queryClient]);

  const value = useMemo(() => ({ identity, scope, selection, select, range, setRange, period }),
    [identity, scope, selection, select, range, period]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useWorkspace() {
  const value = useContext(Context);
  if (!value) throw new Error("useWorkspace requires WorkspaceProvider");
  return value;
}

export function levelScope(scope: Scope, level: Level): Scope {
  if (level === "none") return { identity: scope.identity };
  if (level === "tenant") return { identity: scope.identity, tenant: scope.tenant };
  if (level === "organization") return { identity: scope.identity, tenant: scope.tenant, organization: scope.organization };
  return scope;
}

/**
 * Read a backend resource in the current workspace scope. The query key is
 * partitioned by identity, tenant and workspace, and requests are cancelled
 * through the abort signal when the context changes.
 */
export function useScopedQuery<T extends z.ZodType>(
  path: string | null, schema: T,
  options: { level?: Level; query?: Query; enabled?: boolean } &
    Omit<UseQueryOptions<z.infer<T>, ApiError>, "queryKey" | "queryFn" | "enabled"> = {},
) {
  const { scope } = useWorkspace();
  const { level = "scoped", query, enabled = true, ...rest } = options;
  const ready = path !== null && enabled && (level === "none" || (!!scope.tenant && (level === "tenant" || !!scope.organization)));
  return useQuery<z.infer<T>, ApiError>({
    queryKey: resourceKey(levelScope(scope, level), path ?? "-", query),
    queryFn: ({ signal }) => apiGet(path!, schema, { headers: scopeHeaders(scope, level), query, signal }),
    enabled: ready,
    ...rest,
  });
}
