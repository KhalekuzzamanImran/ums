"use client";

import { LayoutDashboard } from "lucide-react";
import Link from "next/link";
import { DashboardErrors, dashboardIndex, useDashboards } from "@/components/dashboard/dashboard-view";
import { PageHeader } from "@/components/shell/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/states";
import { useWorkspaceLabels } from "@/components/workspace/workspace-selector";
import { useWorkspace } from "@/lib/workspace";

export default function DashboardsPage() {
  const { selection } = useWorkspace();
  const labels = useWorkspaceLabels();
  const { dashboards, pending, errors, refetch } = useDashboards();
  const index = dashboardIndex(dashboards);
  return <div>
    <PageHeader title="Dashboards" description={`Published dashboards readable in ${labels.title}.`} />
    {!selection.organization ? <EmptyState icon={LayoutDashboard} title="Select a workspace">Choose an organization in the workspace selector.</EmptyState>
      : pending ? <div className="grid gap-3 sm:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-20" />)}</div>
      : errors.length && !index.length ? <DashboardErrors errors={errors} onRetry={refetch} />
      : !index.length ? <EmptyState icon={LayoutDashboard} title="No dashboards">Nothing is published for this scope.</EmptyState>
      : <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{index.map((entry) => <Link key={entry.code} href={`/dashboards/${encodeURIComponent(entry.code)}`}
        className="rounded-lg border border-border bg-surface p-4 shadow-card hover:border-primary/40">
        <p className="text-sm font-semibold">{entry.label}</p>
        <p className="mt-1 text-xs text-muted-foreground">{entry.widgets} widgets · {[...new Set(entry.groups)].join(", ")}</p></Link>)}</div>}
  </div>;
}
