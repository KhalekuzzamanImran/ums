"use client";

import { ArrowRight, Droplets, Factory, Flame, Fuel, Gauge, Network, Thermometer, Wind, Zap, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";
import { dashboardIndex, useDashboards } from "@/components/dashboard/dashboard-view";
import { PageHeader } from "@/components/shell/page-header";
import { useNavigation } from "@/components/shell/sidebar";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { utilityDashboardMap, utilityPage } from "@/lib/api/schemas";
import { flattenNavigation, type ResolvedNavItem } from "@/lib/navigation";
import { useScopedQuery } from "@/lib/workspace";

const ICONS: [RegExp, LucideIcon][] = [[/elec|power/i, Zap], [/water/i, Droplets], [/gas/i, Flame], [/diesel|fuel|oil/i, Fuel],
  [/steam/i, Thermometer], [/air/i, Wind], [/thermal|heat/i, Thermometer]];
const iconFor = (text: string) => ICONS.find(([pattern]) => pattern.test(text))?.[1] ?? Gauge;

/** Navigation entries under utility routes, as configured for this scope by the backend. */
function utilityEntries(items: ResolvedNavItem[]) {
  return flattenNavigation(items).filter((entry) => entry.href.startsWith("/dashboards/"));
}

export default function UtilitiesPage() {
  const catalog = useScopedQuery("catalog/utilities/", utilityPage, { level: "tenant", query: { page_size: 100 }, staleTime: 600_000, retry: false });
  const navigation = useNavigation();
  const { dashboards, pending } = useDashboards();
  const index = useMemo(() => dashboardIndex(dashboards), [dashboards]);
  const entries = utilityEntries(navigation.items);
  // The service maps utilities to dashboards by template declaration (UI-12); label matching
  // is only the fallback for services without that route (404).
  const mapping = useScopedQuery("workspace/utility-dashboards/", utilityDashboardMap, { retry: false, staleTime: 120_000 });
  const mapped = useMemo(() => new Map((mapping.data?.results ?? []).map((row) => [row.utility.code, row.dashboards])), [mapping.data]);
  const matchByLabel = mapping.error?.status === 404;
  const targetsFor = (name: string, code: string) => {
    if (!matchByLabel) return (mapped.get(code) ?? []).map((d) => ({ label: d.label, href: `/dashboards/${encodeURIComponent(d.code)}` }));
    const found = findDashboard(name, code);
    return found ? [found] : [];
  };
  const checking = mapping.isPending || (matchByLabel && pending);
  const findDashboard = (name: string, code: string) => entries.find((entry) => entry.label.toLowerCase().includes(name.toLowerCase()))
    ?? index.filter((d) => d.label.toLowerCase().includes(name.toLowerCase()) || d.code.includes(code.toLowerCase()))
      .map((d) => ({ label: d.label, href: `/dashboards/${encodeURIComponent(d.code)}`, trail: [] as string[] }))[0];

  return <div className="space-y-6">
    <PageHeader title="Utility Overview" description="The utility catalog and the utility dashboards configured for this workspace." />
    <section>
      <h2 className="mb-2 text-sm font-semibold">Utilities</h2>
      {catalog.isPending ? <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28" />)}</div>
        : catalog.error ? <ErrorState error={catalog.error} subject="the utility catalog" />
        : !catalog.data.results.length ? <EmptyState title="No utilities in the catalog" />
        : <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{catalog.data.results.filter((u) => u.is_active !== false).map((utility) => {
          const Icon = iconFor(`${utility.code} ${utility.name}`);
          const targets = checking ? [] : targetsFor(utility.name, utility.code);
          return <div key={utility.public_id} className="flex flex-col rounded-lg border border-border bg-surface p-4 shadow-card">
            <div className="flex items-center gap-3"><span className="flex size-9 items-center justify-center rounded-md bg-accent-soft text-accent"><Icon className="size-4" /></span>
              <div className="min-w-0"><p className="truncate text-sm font-semibold">{utility.name}</p><p className="text-xs text-muted-foreground">{utility.code}</p></div></div>
            {utility.description && <p className="mt-2 line-clamp-2 text-xs text-muted-foreground">{utility.description}</p>}
            <div className="mt-auto flex flex-col items-start gap-1 pt-3">{targets.length ? targets.map((target) =>
              <Link key={target.href} href={target.href} className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
                Open {target.label}<ArrowRight className="size-3" /></Link>)
              : mapping.error && !matchByLabel ? <Badge tone="warning">Dashboards unavailable</Badge>
              : <Badge>{checking ? "Checking…" : "No dashboard configured in this scope"}</Badge>}</div>
          </div>;
        })}</div>}
    </section>
    <section>
      <h2 className="mb-2 text-sm font-semibold">Utility systems and distribution</h2>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <Link href="/electrical" className="flex items-center gap-3 rounded-lg border border-border bg-surface p-4 shadow-card hover:border-primary/40">
          <Network className="size-5 text-primary" /><div><p className="text-sm font-semibold">Electrical monitoring</p><p className="text-xs text-muted-foreground">Sources, feeders and loads</p></div></Link>
        {entries.map((entry) => <Link key={entry.href} href={entry.href} className="flex items-center gap-3 rounded-lg border border-border bg-surface p-4 shadow-card hover:border-primary/40">
          <Factory className="size-5 text-accent" /><div className="min-w-0"><p className="truncate text-sm font-semibold">{entry.label}</p>
            <p className="truncate text-xs text-muted-foreground">{entry.trail.join(" › ") || "Dashboard"}</p></div></Link>)}
      </div>
    </section>
  </div>;
}
