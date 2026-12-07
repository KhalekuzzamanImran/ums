"use client";

import { ChevronDown, CircleSlash, Gauge, PanelLeftClose, PanelLeftOpen, Settings, Zap } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { dashboardIndex, useDashboards } from "@/components/dashboard/dashboard-view";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip } from "@/components/ui/tooltip";
import { WorkspaceSelector } from "@/components/workspace/workspace-selector";
import { useQueries } from "@tanstack/react-query";
import { apiGet, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { resourceKey } from "@/lib/api/keys";
import { navigation as navigationSchema } from "@/lib/api/schemas";
import { useStored, writeStored } from "@/lib/stored";
import { MODULES, pruneUnreadableDashboards, resolveNavigation, type ResolvedNavItem } from "@/lib/navigation";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";
import { z } from "zod";

type ShellState = { collapsed: boolean; setCollapsed: (v: boolean) => void; mobileOpen: boolean; setMobileOpen: (v: boolean) => void };
const ShellContext = createContext<ShellState>({ collapsed: false, setCollapsed: () => {}, mobileOpen: false, setMobileOpen: () => {} });
export const useShell = () => useContext(ShellContext);

export function ShellProvider({ children }: { children: ReactNode }) {
  const collapsed = useStored("local", "ums.sidebar") === "compact";
  const [mobileOpen, setMobileOpen] = useState(false);
  const setCollapsed = (value: boolean) => {
    writeStored("local", "ums.sidebar", value ? "compact" : "expanded");
  };
  return <ShellContext.Provider value={{ collapsed, setCollapsed, mobileOpen, setMobileOpen }}>{children}</ShellContext.Provider>;
}

/** The backend-generated workspace navigation for the current scope. */
export function useNavigation() {
  const query = useScopedQuery("workspace/navigation/", navigationSchema, { staleTime: 60_000 });
  const { dashboards, pending, errors } = useDashboards();
  // A forbidden group simply has no dashboards for this user; any other failure keeps every entry.
  const failed = errors.some((error) => !(error instanceof ApiError && error.forbidden));
  const readable = useMemo(() => pending || failed ? null : new Set(dashboardIndex(dashboards).map((entry) => entry.code)),
    [dashboards, pending, failed]);
  const items = useMemo(() => query.data ? pruneUnreadableDashboards(resolveNavigation(query.data.items), readable) : [], [query.data, readable]);
  return { ...query, items };
}

/** Built-in modules appear only while their API answers successfully in this scope. */
export function useModules() {
  const { scope } = useWorkspace();
  const ready = !!scope.tenant && !!scope.organization;
  const results = useQueries({
    queries: MODULES.map((module) => ({
      queryKey: resourceKey(scope, module.probe, { page_size: 1 }),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        apiGet(module.probe, z.unknown(), { headers: scopeHeaders(scope), query: { page_size: 1 }, signal }),
      enabled: ready, staleTime: 120_000, retry: false,
    })),
  });
  return MODULES.filter((_, index) => results[index].isSuccess);
}

function isActive(pathname: string, href: string | null) {
  if (!href) return false;
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(href + "/");
}

function containsActive(item: ResolvedNavItem, pathname: string): boolean {
  return isActive(pathname, item.href) || item.children.some((child) => containsActive(child, pathname));
}

function NavLink({ href, label, icon: Icon, depth = 0, compact, active, disabled, onNavigate }: {
  href: string | null; label: string; icon: ResolvedNavItem["icon"]; depth?: number; compact: boolean; active: boolean;
  disabled?: boolean; onNavigate?: () => void;
}) {
  const classes = cn("group relative flex h-8 items-center gap-2.5 rounded-md text-[13px] transition-colors",
    compact ? "w-10 justify-center" : "pr-2",
    active ? "bg-nav-active/15 font-medium text-white" : "text-nav-muted hover:bg-white/5 hover:text-nav-foreground",
    disabled && "cursor-not-allowed opacity-50 hover:bg-transparent");
  const style = compact ? undefined : { paddingLeft: 10 + depth * 16 };
  const body = <>
    {active && <span aria-hidden className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-nav-active" />}
    {depth === 0 || compact ? <Icon className={cn("size-4 shrink-0", active && "text-blue-300")} />
      : <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", active ? "bg-blue-300" : "bg-slate-600")} />}
    {!compact && <span className="truncate">{label}</span>}
    {!compact && disabled && <CircleSlash className="ml-auto size-3.5" />}
  </>;
  const link = disabled || !href
    ? <span className={classes} style={style} aria-disabled="true">{body}</span>
    : <Link href={href} className={classes} style={style} aria-current={active ? "page" : undefined} onClick={onNavigate}>{body}</Link>;
  return <Tooltip content={disabled ? `${label} (not supported by this application version)` : label} disabled={!compact && !disabled}>{link}</Tooltip>;
}

function NavTree({ items, depth, compact, pathname, onNavigate }: {
  items: ResolvedNavItem[]; depth: number; compact: boolean; pathname: string; onNavigate?: () => void;
}) {
  return <ul className="space-y-0.5">{items.map((item) => <NavBranch key={item.code} item={item} depth={depth} compact={compact}
    pathname={pathname} onNavigate={onNavigate} />)}</ul>;
}

function NavBranch({ item, depth, compact, pathname, onNavigate }: {
  item: ResolvedNavItem; depth: number; compact: boolean; pathname: string; onNavigate?: () => void;
}) {
  const hasChildren = item.children.length > 0;
  // Groups follow the active route until the user toggles them explicitly.
  const [toggled, setOpen] = useState<boolean | null>(null);
  const open = toggled ?? (containsActive(item, pathname) || depth === 0);
  if (!hasChildren) {
    return <li><NavLink href={item.href} label={item.label} icon={item.icon} depth={depth} compact={compact}
      active={isActive(pathname, item.href)} disabled={!item.supported} onNavigate={onNavigate} /></li>;
  }
  if (compact) {
    // Compact mode shows group entries as icons; their first navigable child is the target.
    const first = item.href ?? item.children.find((child) => child.href)?.href ?? null;
    return <li><NavLink href={first} label={item.label} icon={item.icon} compact active={containsActive(item, pathname)} onNavigate={onNavigate} /></li>;
  }
  return <li>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
      className={cn("flex h-8 w-full items-center gap-2.5 rounded-md pr-2 text-left text-[13px] text-nav-muted hover:bg-white/5 hover:text-nav-foreground",
        containsActive(item, pathname) && "text-nav-foreground")} style={{ paddingLeft: 10 + depth * 16 }}>
      {depth === 0 ? <item.icon className="size-4 shrink-0" /> : <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-slate-600" />}
      <span className="truncate">{item.label}</span>
      <ChevronDown className={cn("ml-auto size-3.5 shrink-0 transition-transform", !open && "-rotate-90")} />
    </button>
    {open && <div className="mt-0.5"><NavTree items={item.children} depth={depth + 1} compact={false} pathname={pathname} onNavigate={onNavigate} /></div>}
  </li>;
}

function SectionLabel({ children, compact }: { children: string; compact: boolean }) {
  return compact ? <div aria-hidden className="mx-auto my-2 h-px w-6 bg-nav-border" />
    : <p className="px-2.5 pb-1 pt-4 text-[10px] font-semibold uppercase tracking-wider text-slate-500">{children}</p>;
}

function SidebarBody({ compact, onNavigate }: { compact: boolean; onNavigate?: () => void }) {
  const pathname = usePathname();
  const { selection, identity } = useWorkspace();
  const navigation = useNavigation();
  const modules = useModules();
  const { setCollapsed } = useShell();
  const sections = [...new Set(modules.map((module) => module.section))];

  return <div className="flex h-full flex-col bg-nav text-nav-foreground">
    <div className={cn("flex h-14 shrink-0 items-center gap-2.5 border-b border-nav-border", compact ? "justify-center px-0" : "px-4")}>
      <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-white"><Zap className="size-4" /></span>
      {!compact && <span className="leading-tight">
        <span className="block text-sm font-semibold tracking-tight text-white">Common UMS</span>
        <span className="block text-[10px] uppercase tracking-wider text-nav-muted">Utility intelligence</span>
      </span>}
    </div>
    <div className={cn("shrink-0 pt-3", compact ? "px-2" : "px-3")}><WorkspaceSelector compact={compact} /></div>

    <nav aria-label="Primary" className={cn("min-h-0 flex-1 overflow-y-auto overflow-x-hidden pb-4 scrollbar-nav", compact ? "px-2" : "px-3")}>
      <SectionLabel compact={compact}>Overview</SectionLabel>
      <ul className="space-y-0.5"><li><NavLink href="/" label="Overview" icon={Gauge} compact={compact} active={pathname === "/"} onNavigate={onNavigate} /></li></ul>

      {selection.organization && <>
        <SectionLabel compact={compact}>Workspace</SectionLabel>
        {navigation.isPending ? <div className="space-y-1.5 px-1">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-7 bg-white/5" />)}</div>
          : navigation.error ? <p className={cn("px-2.5 text-xs text-nav-muted", compact && "sr-only")}>Navigation is unavailable in this scope.</p>
          : navigation.items.length === 0 ? <p className={cn("px-2.5 text-xs text-nav-muted", compact && "sr-only")}>No modules are configured for this scope.</p>
          : <NavTree items={navigation.items} depth={0} compact={compact} pathname={pathname} onNavigate={onNavigate} />}
        {sections.map((section) => <div key={section}>
          <SectionLabel compact={compact}>{section}</SectionLabel>
          <ul className="space-y-0.5">{modules.filter((m) => m.section === section).map((module) => <li key={module.code}>
            <NavLink href={module.href} label={module.label} icon={module.icon} compact={compact} active={isActive(pathname, module.href)} onNavigate={onNavigate} />
          </li>)}</ul>
        </div>)}
      </>}
    </nav>

    <div className={cn("shrink-0 space-y-0.5 border-t border-nav-border py-2", compact ? "px-2" : "px-3")}>
      <NavLink href="/settings" label="Settings" icon={Settings} compact={compact} active={pathname === "/settings"} onNavigate={onNavigate} />
      <div className={cn("flex items-center gap-2.5 rounded-md py-1.5", compact ? "justify-center" : "px-2.5")}>
        <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-slate-700 text-[11px] font-semibold uppercase text-white">
          {(identity.first_name[0] ?? identity.email[0] ?? "?")}{identity.last_name[0] ?? ""}
        </span>
        {!compact && <span className="min-w-0 flex-1 leading-tight">
          <span className="block truncate text-xs font-medium text-white">{[identity.first_name, identity.last_name].filter(Boolean).join(" ") || "Signed in"}</span>
          <span className="block truncate text-[11px] text-nav-muted">{identity.email}</span>
        </span>}
      </div>
      <div className="hidden lg:block">
        <Tooltip content={compact ? "Expand sidebar" : "Collapse sidebar"}>
          <button type="button" onClick={() => setCollapsed(!compact)} aria-label={compact ? "Expand sidebar" : "Collapse sidebar"}
            className={cn("flex h-8 items-center gap-2.5 rounded-md text-xs text-nav-muted hover:bg-white/5 hover:text-nav-foreground", compact ? "w-10 justify-center" : "w-full px-2.5")}>
            {compact ? <PanelLeftOpen className="size-4" /> : <><PanelLeftClose className="size-4" />Collapse</>}
          </button>
        </Tooltip>
      </div>
    </div>
  </div>;
}

export function Sidebar() {
  const { collapsed, mobileOpen, setMobileOpen } = useShell();
  return <>
    <aside aria-label="Sidebar" className={cn("sticky top-0 hidden h-dvh shrink-0 transition-[width] duration-200 lg:block", collapsed ? "w-[3.75rem]" : "w-64")}>
      <SidebarBody compact={collapsed} />
    </aside>
    <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
      <SheetContent side="left" title="Navigation" className="w-72 border-nav-border bg-nav p-0 text-nav-foreground [&>div:first-child]:hidden">
        <SidebarBody compact={false} onNavigate={() => setMobileOpen(false)} />
      </SheetContent>
    </Sheet>
  </>;
}

