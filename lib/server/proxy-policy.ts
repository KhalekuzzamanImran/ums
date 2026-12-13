/**
 * Allowlist of backend API paths reachable through the browser proxy. The
 * backend remains the authorization authority; this list only stops the proxy
 * from becoming a general-purpose relay. Platform administration, onboarding,
 * edge and license mutation routes are not reachable from the browser; tenant
 * organization administration (`admin/...`, UI-14) is, and the service enforces
 * its organization-wide grants and no-escalation rules.
 */
const UUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const CODE = "[A-Za-z0-9][A-Za-z0-9._-]{0,99}";

const READ = [
  "auth/me/", "auth/me/tenants/", "auth/me/workspaces/", "metric-bindings/", "search/", "workspace/utility-dashboards/", "electrical/topology/",
  "organizations/", `organizations/${UUID}/`, "organization-units/", "sites/", `sites/${UUID}/`,
  "locations/", `locations/${UUID}/`, "devices/", `devices/${UUID}/`,
  "catalog/utilities/", "catalog/units/",
  "workspace/navigation/", "workspace/options/", "workspace/templates/", "workspace/revisions/",
  `workspace/(?:dashboards|analytics-dashboards|equipment-analytics-dashboards|operations-dashboards|indicator-dashboards)/`,
  `workspace/(?:dashboards|analytics-dashboards|equipment-analytics-dashboards|operations-dashboards|indicator-dashboards)/${CODE}/widgets/${CODE}/`,
  `bms/devices/${UUID}/(?:latest|history)/`,
  `telemetry/devices/${UUID}/metrics/${UUID}/freshness/`,
  `analytics/devices/${UUID}/(?:consumption|production|peak-demand|interval-demand|consumption-trend|production-trend)/`,
  `equipment/assets/${UUID}/`, `equipment/assets/${UUID}/(?:roles|readiness)/`,
  `equipment/assets/${UUID}/analytics/(?:period|intensity|runtime|energy-efficiency)/`,
  "alerts/instances/", "alerts/feed/", `alerts/(?:instances|derived|numeric)/${UUID}/`, `alerts/(?:instances|derived|numeric)/${UUID}/events/`,
  "notifications/inbox/", "maintenance/work-orders/", "maintenance/work-orders/feed/", `maintenance/work-orders/${UUID}/`,
  "reports/definitions/", "reports/rollup-revisions/", "reports/runs/mine/", `reports/runs/${UUID}/`, `reports/artifacts/${UUID}/`,
  "admin/permissions/", "admin/roles/", "admin/memberships/", "admin/audit/", "admin/organization/", "admin/entitlements/",
  "admin/invitations/", "admin/invitations/roles/", `admin/invitations/${UUID}/`,
];
const WRITE = [
  "workspace/revisions/",
  `alerts/(?:instances|derived|numeric)/${UUID}/`,
  `notifications/inbox/${UUID}/read/`,
  "maintenance/work-orders/", `maintenance/work-orders/${UUID}/`,
  "reports/runs/",
  "admin/roles/", "admin/memberships/", `admin/memberships/${UUID}/revoke/`,
  "admin/invitations/", `admin/invitations/${UUID}/(?:resend|revoke)/`,
];
const PATCH = [`admin/roles/${UUID}/`, `admin/memberships/${UUID}/`, "admin/organization/"];

const compile = (patterns: string[]) => new RegExp(`^(?:${patterns.join("|")})$`);
const readPattern = compile(READ);
const writePattern = compile(WRITE);
const patchPattern = compile(PATCH);

export function isInvitationTokenRoute(method: string, path: string) {
  return method === "POST" && (path === "auth/invitations/preview/" || path === "auth/invitations/accept/");
}

export function allowedPath(method: string, path: string) {
  if (path.includes("..") || path.includes("//") || path.includes("\\")) return false;
  if (method === "GET") return readPattern.test(path);
  if (method === "POST") return writePattern.test(path) || isInvitationTokenRoute(method, path);
  if (method === "PATCH") return patchPattern.test(path);
  return false;
}

export const SCOPE_HEADERS = ["X-Tenant-ID", "X-Organization-ID", "X-Site-ID", "X-Location-ID"] as const;
const uuidPattern = new RegExp(`^${UUID}$`);

/** Copy only well-formed workspace scope headers from the browser request. */
export function scopeHeadersFrom(source: Headers) {
  const headers = new Headers();
  for (const name of SCOPE_HEADERS) {
    const value = source.get(name);
    if (value === null) continue;
    if (!uuidPattern.test(value)) return null;
    headers.set(name, value);
  }
  return headers;
}

/** POSTs and PATCHes must come from this origin with the frontend's explicit request marker. */
export function sameOrigin(request: Request) {
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  if (request.headers.get("x-ums-request") !== "1" || !origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}
