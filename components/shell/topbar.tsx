"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Bell, CalendarRange, ChevronRight, CornerDownLeft, Loader2, LogOut, Menu, Monitor, Moon, Search, Sun, UserRound,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { signOut } from "@/app/actions";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Dialog } from "@/components/ui/sheet";
import { useWorkspaceLabels } from "@/components/workspace/workspace-selector";
import { inbox, searchResult, type SearchHit } from "@/lib/api/schemas";
import { flattenNavigation, MODULES } from "@/lib/navigation";
import { RANGE_PRESETS, type RangePreset } from "@/lib/range";
import { useTheme, type ThemePreference } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";
import { useModules, useNavigation, useShell } from "./sidebar";

const STATIC_PAGES: Record<string, string> = {
  "/": "Overview", "/dashboards": "Dashboards", "/utilities": "Utility Overview", "/electrical": "Electrical Monitoring",
  "/reports": "Reports & Exports", "/admin": "Administration", "/settings": "Settings",
  ...Object.fromEntries(MODULES.map((module) => [module.href, module.label])),
};

export function usePageLabel() {
  const pathname = usePathname();
  const navigation = useNavigation();
  const entries = useMemo(() => flattenNavigation(navigation.items), [navigation.items]);
  const nav = entries.find((entry) => entry.href === pathname);
  if (nav) return nav.label;
  if (STATIC_PAGES[pathname]) return STATIC_PAGES[pathname];
  const prefix = Object.keys(STATIC_PAGES).filter((key) => key !== "/" && pathname.startsWith(key + "/")).sort((a, b) => b.length - a.length)[0];
  return prefix ? STATIC_PAGES[prefix] : "Workspace";
}

function Breadcrumbs() {
  const labels = useWorkspaceLabels();
  const page = usePageLabel();
  const crumbs = [labels.organization ?? labels.tenant, ...labels.path.map((node) => node.label)].filter(Boolean) as string[];
  // Narrow screens keep the most specific scope and the page so the context is never hidden.
  return <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-xs md:text-[13px]">
    {crumbs.map((crumb, index) => <span key={index} className={cn("min-w-0 items-center gap-1 text-muted-foreground",
      index === crumbs.length - 1 ? "flex" : "hidden md:flex")}>
      <span className="truncate max-w-28 md:max-w-40">{crumb}</span><ChevronRight className="size-3.5 shrink-0 text-subtle-foreground" />
    </span>)}
    <span aria-current="page" className="truncate font-medium text-foreground">{page}</span>
  </nav>;
}

const HIT_LABEL: Record<SearchHit["type"], string> = { location: "Location", device: "Device", equipment: "Equipment", controller: "Controller" };

/** Where a resource hit opens; the destination page re-authorizes in the hit's site context. */
export function hitDestination(hit: SearchHit) {
  if (hit.type === "equipment") return `/equipment/${hit.id}`;
  if (hit.type === "location") return "/monitoring/locations";
  return "/monitoring/devices";
}

function useDebounced(value: string, delay = 250) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => { const timer = window.setTimeout(() => setDebounced(value), delay); return () => window.clearTimeout(timer); }, [value, delay]);
  return debounced;
}

/** Search authorized navigation entries and, through the service's scoped search (UI-11), resources. */
function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const router = useRouter();
  const { selection, select } = useWorkspace();
  const navigation = useNavigation();
  const modules = useModules();
  const entries = useMemo(() => [
    { label: "Overview", href: "/", trail: [] as string[] },
    ...flattenNavigation(navigation.items),
    ...modules.map((module) => ({ label: module.label, href: module.href, trail: [module.section] })),
  ], [navigation.items, modules]);
  const term = useDebounced(text.trim());
  const searchable = open && term.length >= 2 && term.length <= 100;
  const hits = useScopedQuery(searchable ? "search/" : null, searchResult, {
    level: "organization", query: { q: term }, retry: false, staleTime: 30_000,
  });
  const needle = text.trim().toLowerCase();
  const pages = needle ? entries.filter((entry) => `${entry.label} ${entry.trail.join(" ")}`.toLowerCase().includes(needle)) : entries;
  // A service without the search API (404) keeps page search only; other failures are shown.
  const searchUnavailable = hits.error?.status === 404;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.key === "k" || event.key === "K") && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        setOpen((value) => !value);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const openHit = (hit: SearchHit) => {
    setOpen(false);
    if (hit.site && selection.tenant && selection.organization) {
      select({ tenant: selection.tenant, organization: selection.organization, site: hit.site, ...(hit.location ? { location: hit.location } : {}) });
    }
    router.push(hitDestination(hit));
  };
  const itemClass = "flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 text-sm data-[selected=true]:bg-primary-soft data-[selected=true]:text-primary";

  return <>
    <button type="button" onClick={() => setOpen(true)} aria-label="Search"
      className="flex h-9 w-9 items-center gap-2 rounded-md border border-border bg-surface px-2.5 text-sm text-subtle-foreground hover:border-border-strong sm:w-56 lg:w-72">
      <Search className="size-4 shrink-0" /><span className="hidden flex-1 text-left sm:inline">Search…</span>
      <kbd className="hidden rounded border border-border bg-surface-muted px-1.5 font-mono text-[10px] text-muted-foreground sm:inline">Ctrl K</kbd>
    </button>
    <Dialog open={open} onOpenChange={(next) => { setOpen(next); if (!next) setText(""); }} title="Search"
      description="Pages, locations, devices, equipment and controllers you are authorized to open in this organization.">
      <Command label="Search" shouldFilter={false} className="overflow-hidden rounded-lg border border-border">
        <div className="flex items-center gap-2 border-b border-border px-3">
          <Search className="size-4 text-subtle-foreground" />
          <Command.Input autoFocus value={text} onValueChange={setText} maxLength={100} placeholder="Type a page, location, device or equipment name…"
            className="h-10 flex-1 bg-transparent text-sm outline-none placeholder:text-subtle-foreground" />
          {hits.isFetching && <Loader2 className="size-4 animate-spin text-subtle-foreground" />}
        </div>
        <Command.List className="max-h-80 overflow-y-auto p-1 scrollbar-thin">
          {!pages.length && !(hits.data?.results.length) && !hits.isFetching &&
            <div className="px-3 py-6 text-center text-sm text-muted-foreground">No authorized page or resource matches.</div>}
          {pages.length > 0 && <Command.Group heading="Pages" className="[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-muted-foreground">
            {pages.map((entry) => <Command.Item key={entry.href + entry.label} value={`page ${entry.href} ${entry.label}`}
              onSelect={() => { setOpen(false); router.push(entry.href); }} className={itemClass}>
              <span className="flex-1 truncate">{entry.label}</span>
              {entry.trail.length > 0 && <span className="truncate text-xs text-muted-foreground">{entry.trail.join(" › ")}</span>}
              <CornerDownLeft className="size-3.5 opacity-50" />
            </Command.Item>)}</Command.Group>}
          {searchable && !searchUnavailable && hits.data && hits.data.results.length > 0 &&
            <Command.Group heading="Resources" className="[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-muted-foreground">
              {hits.data.results.map((hit) => <Command.Item key={`${hit.type}:${hit.id}`} value={`${hit.type} ${hit.id}`} onSelect={() => openHit(hit)} className={itemClass}>
                <span className="flex-1 truncate">{hit.name}</span>
                <span className="truncate font-mono text-xs text-muted-foreground">{hit.code}</span>
                <span className="rounded border border-border px-1 text-[10px] text-muted-foreground">{HIT_LABEL[hit.type]}</span>
              </Command.Item>)}
            </Command.Group>}
          {searchable && hits.data && hits.data.truncated.length > 0 &&
            <p className="px-2.5 py-1 text-xs text-muted-foreground">More {hits.data.truncated.map((type) => HIT_LABEL[type as SearchHit["type"]]?.toLowerCase() ?? type).join(", ")} results exist; refine the search.</p>}
          {searchable && hits.error && !searchUnavailable &&
            <p role="alert" className="px-2.5 py-1 text-xs text-critical">Resource search failed: {hits.error.message}</p>}
        </Command.List>
      </Command>
    </Dialog>
  </>;
}

function RangeSelect() {
  const { range, setRange } = useWorkspace();
  const label = RANGE_PRESETS.find((preset) => preset.value === range)?.label;
  return <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <Button variant="outline" size="sm" className="h-9" aria-label={`Time range: ${label}`}>
        <CalendarRange /><span className="hidden xl:inline">{label}</span>
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent>
      <DropdownMenuLabel>Analysis period</DropdownMenuLabel>
      <DropdownMenuRadioGroup value={range} onValueChange={(value) => setRange(value as RangePreset)}>
        {RANGE_PRESETS.map((preset) => <DropdownMenuRadioItem key={preset.value} value={preset.value}>{preset.label}</DropdownMenuRadioItem>)}
      </DropdownMenuRadioGroup>
    </DropdownMenuContent>
  </DropdownMenu>;
}

function Notifications() {
  const { selection } = useWorkspace();
  const query = useScopedQuery(selection.organization ? "notifications/inbox/" : null, inbox, {
    retry: false, refetchInterval: 120_000, staleTime: 60_000,
  });
  if (!query.data) return null;
  const unread = query.data.results.filter((item) => item.read_at === null).length;
  return <Button asChild variant="ghost" size="icon" className="relative" aria-label={`Notifications, ${unread} unread`}>
    <Link href="/operations/notifications">
      <Bell />
      {unread > 0 && <span className="absolute right-1 top-1 flex min-w-4 items-center justify-center rounded-full bg-critical px-1 text-[10px] font-semibold leading-4 text-white">
        {unread > 9 || query.data.truncated ? "9+" : unread}</span>}
    </Link>
  </Button>;
}

function ThemeMenu() {
  const { preference, resolved, setPreference } = useTheme();
  return <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <Button variant="ghost" size="icon" aria-label="Theme">{resolved === "dark" ? <Moon /> : <Sun />}</Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent>
      <DropdownMenuLabel>Appearance</DropdownMenuLabel>
      <DropdownMenuRadioGroup value={preference} onValueChange={(value) => setPreference(value as ThemePreference)}>
        <DropdownMenuRadioItem value="light"><Sun />Light</DropdownMenuRadioItem>
        <DropdownMenuRadioItem value="dark"><Moon />Dark</DropdownMenuRadioItem>
        <DropdownMenuRadioItem value="system"><Monitor />System</DropdownMenuRadioItem>
      </DropdownMenuRadioGroup>
    </DropdownMenuContent>
  </DropdownMenu>;
}

/** Signing out revokes the refresh token server-side and purges all cached tenant data first. */
export function useSignOut() {
  const queryClient = useQueryClient();
  return async () => {
    await queryClient.cancelQueries();
    queryClient.clear();
    for (const key of Object.keys(window.sessionStorage)) if (key.startsWith("ums.")) window.sessionStorage.removeItem(key);
    await signOut();
  };
}

function ProfileMenu() {
  const { identity } = useWorkspace();
  const doSignOut = useSignOut();
  const name = [identity.first_name, identity.last_name].filter(Boolean).join(" ");
  return <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <Button variant="ghost" size="icon" aria-label="Account menu"><UserRound /></Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent className="w-60">
      <DropdownMenuLabel className="font-normal">
        <span className="block truncate text-sm font-medium text-foreground">{name || "Signed in"}</span>
        <span className="block truncate text-xs">{identity.email}</span>
      </DropdownMenuLabel>
      <DropdownMenuSeparator />
      <DropdownMenuItem asChild><Link href="/settings"><UserRound />Account and session</Link></DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void doSignOut()} className="text-critical"><LogOut className="text-critical!" />Sign out</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>;
}

export function Topbar() {
  const { setMobileOpen } = useShell();
  return <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-2 border-b border-border bg-surface/90 px-3 backdrop-blur sm:px-4">
    <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation" onClick={() => setMobileOpen(true)}><Menu /></Button>
    <Breadcrumbs />
    <div className="ml-auto flex items-center gap-1.5">
      <CommandPalette />
      <RangeSelect />
      <Notifications />
      <ThemeMenu />
      <ProfileMenu />
    </div>
  </header>;
}
