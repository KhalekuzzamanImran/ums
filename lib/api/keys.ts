/**
 * Every server-state cache entry is partitioned by authenticated identity,
 * tenant and workspace scope, then by resource and parameters, so data from
 * one tenant or workspace can never be served for another.
 */
export type Scope = {
  identity: string;
  tenant?: string;
  organization?: string;
  site?: string;
  location?: string;
};

export function scopeKey(scope: Scope) {
  return ["ums", scope.identity, scope.tenant ?? "-", scope.organization ?? "-",
    scope.site ?? "-", scope.location ?? "-"] as const;
}

export function resourceKey(scope: Scope, path: string, params?: Record<string, string | number | undefined>) {
  const query = params ? Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined)) : {};
  return [...scopeKey(scope), path, query] as const;
}

/** True when a query key belongs to the given identity (used to purge on logout). */
export function belongsToIdentity(key: readonly unknown[], identity: string) {
  return key[0] === "ums" && key[1] === identity;
}

/**
 * True when a query key belongs to a scope other than the current one. A key
 * cached at a wider level ("-" for site, for example) stays valid inside that
 * level; any concrete part that differs from the current scope is foreign.
 */
export function isForeignScope(key: readonly unknown[], scope: Scope) {
  if (key[0] !== "ums") return false;
  const current = scopeKey(scope);
  if (key[1] !== current[1]) return true;
  return current.slice(2).some((part, offset) => key[offset + 2] !== "-" && key[offset + 2] !== part);
}
