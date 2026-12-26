import {
  Activity, Bell, BellRing, Building2, ChartLine, CircleDot, Cpu, FileText, Gauge, LayoutDashboard, Leaf,
  MapPin, Settings, Zap, Factory, type LucideIcon,
} from "lucide-react";
import type { NavItem } from "./api/schemas";

/**
 * Safe registry of backend navigation route keys (validated server-side against
 * `apps.workspace.services.ROUTES`) and icon names (`ICONS`). Anything else is
 * rendered as an unsupported entry instead of being navigated to.
 */
export const ICONS: Record<string, LucideIcon> = {
  dashboard: LayoutDashboard, utility: Zap, equipment: Factory, chart: ChartLine, alarm: Bell,
  document: FileText, settings: Settings,
};

const ROUTES: Record<string, string> = {
  dashboard: "/dashboards", executive_dashboard: "/dashboards", utility_overview: "/utilities",
  utility: "/dashboards", utility_system: "/dashboards", industrial_monitoring: "/monitoring/devices",
  operations: "/operations/alerts", sustainability: "/dashboards", analytics: "/dashboards",
  reports: "/reports", admin: "/admin",
};

const TEMPLATE_PREFIX = "template.";
const SAFE_CODE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;

export type ResolvedNavItem = {
  code: string; label: string; icon: LucideIcon; href: string | null; supported: boolean; children: ResolvedNavItem[];
};

/** Resolve one backend navigation entry to a frontend location. */
export function resolveHref(item: Pick<NavItem, "code" | "route">): string | null {
  if (item.route === null) return null;
  if (!Object.hasOwn(ROUTES, item.route)) return null;
  // Template instances open the dashboards whose code is the navigation code without its prefix.
  if (item.code.startsWith(TEMPLATE_PREFIX)) {
    const code = item.code.slice(TEMPLATE_PREFIX.length);
    return SAFE_CODE.test(code) ? `/dashboards/${encodeURIComponent(code)}` : null;
  }
  const base = ROUTES[item.route];
  if (base === "/dashboards" && SAFE_CODE.test(item.code) && item.route !== "dashboard") {
    return `/dashboards/${encodeURIComponent(item.code)}`;
  }
  return base;
}

export function resolveNavigation(items: NavItem[]): ResolvedNavItem[] {
  return items.map((item) => {
    const href = resolveHref(item);
    return {
      code: item.code, label: item.label,
      icon: Object.hasOwn(ICONS, item.icon) ? ICONS[item.icon] : CircleDot,
      href, supported: item.route === null || href !== null,
      children: resolveNavigation(item.children),
    };
  });
}

/**
 * Drop dashboard entries with no readable dashboard in this scope (the backend lists a
 * dashboard only when some widget's data is readable), and groups left empty. `readable`
 * is null while dashboards are loading or failed, which keeps every entry.
 */
export function pruneUnreadableDashboards(items: ResolvedNavItem[], readable: ReadonlySet<string> | null): ResolvedNavItem[] {
  if (!readable) return items;
  return items.flatMap((item) => {
    const children = pruneUnreadableDashboards(item.children, readable);
    const code = item.href?.startsWith("/dashboards/") ? decodeURIComponent(item.href.slice("/dashboards/".length)) : null;
    if (code && !readable.has(code)) return [];
    if (!item.href && item.children.length > 0 && children.length === 0) return [];
    return [{ ...item, children }];
  });
}

/** Flatten for search: only navigable, supported entries, with their ancestor trail. */
export function flattenNavigation(items: ResolvedNavItem[], trail: string[] = []): { label: string; href: string; trail: string[] }[] {
  return items.flatMap((item) => [
    ...(item.href && item.supported ? [{ label: item.label, href: item.href, trail }] : []),
    ...flattenNavigation(item.children, [...trail, item.label]),
  ]);
}

/** Built-in product modules. Each is shown only when its backend API answers in the current scope. */
export type ModuleEntry = { code: string; label: string; href: string; icon: LucideIcon; probe: string; section: string };
export const MODULES: ModuleEntry[] = [
  { code: "alerts", label: "Alarms & Events", href: "/operations/alerts", icon: BellRing, probe: "alerts/feed/", section: "Operations" },
  { code: "notifications", label: "Notifications", href: "/operations/notifications", icon: Bell, probe: "notifications/inbox/", section: "Operations" },
  { code: "devices", label: "Devices & Meters", href: "/monitoring/devices", icon: Cpu, probe: "devices/", section: "Industrial Monitoring" },
  { code: "locations", label: "Location Explorer", href: "/monitoring/locations", icon: MapPin, probe: "locations/", section: "Industrial Monitoring" },
];

export const PAGE_ICONS = { overview: Gauge, utilities: Zap, electrical: Activity, sustainability: Leaf, organization: Building2 };
