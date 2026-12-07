"use client";

import { ArrowRight, Building2, LayoutDashboard } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";
import { DashboardErrors, DashboardLoading, DashboardSections, dashboardIndex, useDashboards } from "@/components/dashboard/dashboard-view";
import { SummaryStrip } from "@/components/pages/summary-strip";
import { PageHeader } from "@/components/shell/page-header";
import { useNavigation } from "@/components/shell/sidebar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { Skeleton } from "@/components/ui/skeleton";
import { useHierarchy } from "@/components/workspace/use-hierarchy";
import { useWorkspaceLabels } from "@/components/workspace/workspace-selector";
import { flattenNavigation } from "@/lib/navigation";
import { useWorkspace } from "@/lib/workspace";

const LEVEL_TEXT = {
  portfolio: "All organizations you are authorized to access.",
  organization: "Organization-wide utility, operations and sustainability overview.",
  site: "Factory overview: utility consumption, equipment health, alerts and maintenance in this site.",
  location: "Location overview: assigned equipment, environmental values and local alerts.",
} as const;

function Portfolio() {
  const { selection, select } = useWorkspace();
  const { tenants, organizations, discoveryUnavailable } = useHierarchy();
  if (!selection.tenant) {
    if (discoveryUnavailable) return <EmptyState icon={Building2} title="Select a tenant">Open the workspace selector and enter your tenant identifier.</EmptyState>;
    if (tenants.isPending) return <Skeleton className="h-40" />;
    if (tenants.error) return <ErrorState error={tenants.error} onRetry={() => tenants.refetch()} subject="your tenants" />;
    if (!tenants.data.tenants.length) return <EmptyState icon={Building2} title="No active tenant membership">Contact your administrator to be granted access.</EmptyState>;
    return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{tenants.data.tenants.map((tenant) => <Card key={tenant.public_id} className="p-4">
      <p className="text-sm font-semibold">{tenant.name}</p><p className="text-xs text-muted-foreground">{tenant.code}</p>
      <Button size="sm" variant="outline" className="mt-3" onClick={() => select({ tenant: tenant.public_id })}>Open<ArrowRight /></Button></Card>)}</div>;
  }
  if (organizations.isPending) return <Skeleton className="h-40" />;
  if (organizations.error) return <ErrorState error={organizations.error} subject="this tenant" />;
  if (!organizations.data.results.length) return <EmptyState icon={Building2} title="No accessible organizations">This tenant has no organizations you can read.</EmptyState>;
  return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{organizations.data.results.map((org) => <Card key={org.public_id} className="p-4">
    <div className="flex items-start gap-3"><span className="flex size-9 items-center justify-center rounded-md bg-primary-soft text-primary"><Building2 className="size-4" /></span>
      <div className="min-w-0"><p className="truncate text-sm font-semibold">{org.name}</p><p className="text-xs text-muted-foreground">{org.code}{org.timezone ? ` · ${org.timezone}` : ""}</p></div></div>
    <Button size="sm" variant="outline" className="mt-3" onClick={() => select({ tenant: selection.tenant, organization: org.public_id })}>Open workspace<ArrowRight /></Button>
  </Card>)}</div>;
}

export default function OverviewPage() {
  const { selection } = useWorkspace();
  const labels = useWorkspaceLabels();
  const { dashboards, pending, errors, refetch } = useDashboards();
  const navigation = useNavigation();
  // The primary dashboard is the first dashboard entry the backend navigation offers in this scope.
  const primary = useMemo(() => {
    const codes = flattenNavigation(navigation.items).map((e) => e.href.startsWith("/dashboards/") ? decodeURIComponent(e.href.slice(12)) : null).filter(Boolean) as string[];
    const index = dashboardIndex(dashboards);
    return index.find((entry) => codes.includes(entry.code)) ?? index[0];
  }, [navigation.items, dashboards]);
  const others = dashboardIndex(dashboards).filter((entry) => entry.code !== primary?.code);

  return <div className="space-y-5">
    <PageHeader eyebrow={labels.level === "portfolio" ? "Portfolio" : humanLevel(labels.level, labels.leaf?.detail)} title={labels.title}
      description={LEVEL_TEXT[labels.level]}
      meta={labels.path.length > 0 && <Badge tone="info">{labels.organization}</Badge>} />
    {!selection.organization ? <Portfolio /> : <>
      <SummaryStrip />
      {pending ? <DashboardLoading /> : errors.length && !dashboards.length ? <DashboardErrors errors={errors} onRetry={refetch} />
        : !primary ? <EmptyState icon={LayoutDashboard} title="No dashboards in this scope">No dashboard has been published for this scope, or none of its data is readable for your account.</EmptyState>
        : <section className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">{primary.label}</h2>
            <Button asChild size="sm" variant="ghost"><Link href={`/dashboards/${encodeURIComponent(primary.code)}`}>Open dashboard<ArrowRight /></Link></Button>
          </div>
          <DashboardSections dashboards={dashboards.filter((d) => d.code === primary.code)} />
        </section>}
      {others.length > 0 && <section className="space-y-2"><h2 className="text-sm font-semibold">More dashboards in this scope</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{others.map((entry) => <Link key={entry.code} href={`/dashboards/${encodeURIComponent(entry.code)}`}
          className="rounded-lg border border-border bg-surface p-3.5 shadow-card hover:border-primary/40">
          <p className="truncate text-sm font-medium">{entry.label}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{entry.widgets} widgets · {[...new Set(entry.groups)].join(", ")}</p></Link>)}</div></section>}
    </>}
  </div>;
}

function humanLevel(level: string, detail?: string) {
  if (level === "site") return "Factory / site";
  if (level === "location") return detail ? detail.charAt(0).toUpperCase() + detail.slice(1).toLowerCase() : "Location";
  return "Organization";
}
