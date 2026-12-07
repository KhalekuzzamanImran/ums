"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Bell, CalendarRange, ChevronRight, CornerDownLeft, LogOut, Menu, Monitor, Moon, Search, Sun, UserRound,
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
import { inbox } from "@/lib/api/schemas";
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

/** Search across authorized navigation entries only; resource search needs a backend search API. */
function CommandPalette() {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const navigation = useNavigation();
  const modules = useModules();
  const entries = useMemo(() => [
    { label: "Overview", href: "/", trail: [] as string[] },
    ...flattenNavigation(navigation.items),
    ...modules.map((module) => ({ label: module.label, href: module.href, trail: [module.section] })),
  ], [navigation.items, modules]);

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

  return <>
    <button type="button" onClick={() => setOpen(true)} aria-label="Search navigation"
      className="flex h-9 w-9 items-center gap-2 rounded-md border border-border bg-surface px-2.5 text-sm text-subtle-foreground hover:border-border-strong sm:w-56 lg:w-72">
      <Search className="size-4 shrink-0" /><span className="hidden flex-1 text-left sm:inline">Search pages…</span>
      <kbd className="hidden rounded border border-border bg-surface-muted px-1.5 font-mono text-[10px] text-muted-foreground sm:inline">Ctrl K</kbd>
    </button>
    <Dialog open={open} onOpenChange={setOpen} title="Search" description="Pages and modules you are authorized to open in this workspace.">
      <Command label="Search pages" className="overflow-hidden rounded-lg border border-border">
        <div className="flex items-center gap-2 border-b border-border px-3">
          <Search className="size-4 text-subtle-foreground" />
          <Command.Input autoFocus placeholder="Type a page or module name…" className="h-10 flex-1 bg-transparent text-sm outline-none placeholder:text-subtle-foreground" />
        </div>
        <Command.List className="max-h-80 overflow-y-auto p-1 scrollbar-thin">
          <Command.Empty className="px-3 py-6 text-center text-sm text-muted-foreground">No authorized page matches.</Command.Empty>
          {entries.map((entry) => <Command.Item key={entry.href + entry.label} value={`${entry.label} ${entry.trail.join(" ")}`}
            onSelect={() => { setOpen(false); router.push(entry.href); }}
            className="flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 text-sm data-[selected=true]:bg-primary-soft data-[selected=true]:text-primary">
            <span className="flex-1 truncate">{entry.label}</span>
            {entry.trail.length > 0 && <span className="truncate text-xs text-muted-foreground">{entry.trail.join(" › ")}</span>}
            <CornerDownLeft className="size-3.5 opacity-50" />
          </Command.Item>)}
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
