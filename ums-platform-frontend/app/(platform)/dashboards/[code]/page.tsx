"use client";

import { LayoutDashboard, PencilRuler } from "lucide-react";
import { useParams } from "next/navigation";
import { useState } from "react";
import { DashboardEditor, useRevisions } from "@/components/dashboard/dashboard-editor";
import { DashboardErrors, DashboardLoading, DashboardSections, useDashboards } from "@/components/dashboard/dashboard-view";
import { PageHeader } from "@/components/shell/page-header";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/states";
import { useWorkspaceLabels } from "@/components/workspace/workspace-selector";
import { RANGE_PRESETS } from "@/lib/range";
import { useWorkspace } from "@/lib/workspace";

export default function DashboardPage() {
  const { code } = useParams<{ code: string }>();
  const decoded = decodeURIComponent(code);
  const { selection, range } = useWorkspace();
  const labels = useWorkspaceLabels();
  const { dashboards, pending, errors, refetch } = useDashboards();
  const [editing, setEditing] = useState(false);
  // The edit control is offered only when the revision service answers; the server still authorizes every save.
  const revisions = useRevisions();
  const canEdit = !!revisions.data && !selection.site;
  const matching = dashboards.filter((dashboard) => dashboard.code === decoded);
  const title = matching[0]?.label ?? decoded;

  if (!selection.organization) return <EmptyState icon={LayoutDashboard} title="Select a workspace">Choose an organization in the workspace selector.</EmptyState>;
  return <div>
    <PageHeader title={title} description={`${labels.title} · ${RANGE_PRESETS.find((p) => p.value === range)?.label} for period widgets`}
      actions={!editing && canEdit && <Button variant="outline" size="sm" onClick={() => setEditing(true)}><PencilRuler />Edit dashboard</Button>} />
    {editing ? <DashboardEditor code={decoded} onExit={() => setEditing(false)} />
      : pending ? <DashboardLoading />
      : errors.length && !matching.length ? <DashboardErrors errors={errors} onRetry={refetch} />
      : !matching.length ? <EmptyState icon={LayoutDashboard} title="Dashboard not available">This dashboard is not published for the selected scope, or none of its data is readable for your account.</EmptyState>
      : <DashboardSections dashboards={matching} />}
  </div>;
}
