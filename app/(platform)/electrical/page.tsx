"use client";

import { Network } from "lucide-react";
import { useState } from "react";
import { SYNTHETIC_TOPOLOGY } from "@/components/electrical/synthetic-fixture";
import { TopologyDiagram } from "@/components/electrical/topology-diagram";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StateMessage } from "@/components/ui/states";

/**
 * The backend does not yet expose a configured electrical topology (see the
 * frontend API gaps in PROJECT_STATE.md), so no diagram is drawn from live data.
 */
export default function ElectricalPage() {
  const development = process.env.NODE_ENV !== "production";
  const [preview, setPreview] = useState(false);
  return <div>
    <PageHeader title="Electrical Monitoring" description="Sources, distribution, feeders and loads with configured connectivity and live operating states." />
    {preview ? <div className="space-y-3">
      <div className="flex items-center gap-2"><Badge tone="warning">Synthetic development fixture — not live data</Badge>
        <Button size="sm" variant="ghost" onClick={() => setPreview(false)}>Hide preview</Button></div>
      <TopologyDiagram topology={SYNTHETIC_TOPOLOGY} />
    </div> : <StateMessage icon={Network} title="Topology configuration unavailable"
      action={development ? <Button size="sm" variant="outline" onClick={() => setPreview(true)}>Preview synthetic fixture (development only)</Button> : undefined}>
      No electrical topology is configured for this workspace in the current service version. Connectivity and power flow are never inferred from meter readings.
    </StateMessage>}
  </div>;
}
