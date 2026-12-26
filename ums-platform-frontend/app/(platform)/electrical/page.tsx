"use client";

import { MapPin, Network } from "lucide-react";
import { useMemo, useState } from "react";
import { SYNTHETIC_TOPOLOGY } from "@/components/electrical/synthetic-fixture";
import { TopologyDiagram } from "@/components/electrical/topology-diagram";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, StateMessage } from "@/components/ui/states";
import { electricalTopology, toDiagram } from "@/lib/electrical";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const DESCRIPTION = "Sources, distribution, feeders and loads with configured connectivity and live operating states.";

/** The site's configured topology (UI-13); states and readings come only from configured measurements. */
export default function ElectricalPage() {
  const { selection } = useWorkspace();
  const siteOnly = !!selection.site && !selection.location;
  const topology = useScopedQuery(siteOnly ? "electrical/topology/" : null, electricalTopology, { retry: false, refetchInterval: 30_000 });
  const diagram = useMemo(() => (topology.data ? toDiagram(topology.data) : null), [topology.data]);
  const header = <PageHeader title="Electrical Monitoring" description={DESCRIPTION} />;
  if (!selection.site || selection.location) {
    return <div>{header}<StateMessage icon={MapPin} title="Select a site">
      Electrical topology is configured per site. Choose a site (not a location) in the workspace selector.</StateMessage></div>;
  }
  if (topology.isPending) return <div>{header}<Skeleton className="h-[28rem]" /></div>;
  if (topology.error?.status === 404) return <div>{header}<Unavailable /></div>;
  if (topology.error) return <div>{header}<ErrorState error={topology.error} subject="the electrical topology" onRetry={() => void topology.refetch()} /></div>;
  if (!topology.data.configured || !diagram) {
    return <div>{header}<StateMessage icon={Network} title="No topology configured for this site">
      A platform administrator configures sources, distribution and feeders for {topology.data.site.name}. Connectivity is never inferred from meter readings.
    </StateMessage></div>;
  }
  return <div>{header}<TopologyDiagram topology={diagram} updatedAt={topology.dataUpdatedAt} /></div>;
}

/** Services without the topology API: explain, and offer the labelled synthetic preview in development only. */
function Unavailable() {
  const development = process.env.NODE_ENV !== "production";
  const [preview, setPreview] = useState(false);
  return preview ? <div className="space-y-3">
    <div className="flex items-center gap-2"><Badge tone="warning">Synthetic development fixture — not live data</Badge>
      <Button size="sm" variant="ghost" onClick={() => setPreview(false)}>Hide preview</Button></div>
    <TopologyDiagram topology={SYNTHETIC_TOPOLOGY} />
  </div> : <StateMessage icon={Network} title="Topology configuration unavailable"
    action={development ? <Button size="sm" variant="outline" onClick={() => setPreview(true)}>Preview synthetic fixture (development only)</Button> : undefined}>
    This service version does not expose electrical topology. Connectivity and power flow are never inferred from meter readings.
  </StateMessage>;
}
