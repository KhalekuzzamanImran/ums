"use client";

import { KeyRound } from "lucide-react";
import { Badge, type Tone } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { PROTOCOL_LABELS, protocolReason, tenantEntitlements, type TenantEntitlements } from "@/lib/admin";
import { formatDateTime, humanize } from "@/lib/format";
import { useScopedQuery } from "@/lib/workspace";

const STATE_TONE: Record<TenantEntitlements["license_state"], Tone> = {
  VALID: "success", GRACE: "warning", EXPIRED: "critical", UNAVAILABLE: "neutral", INVALID: "critical", REVOKED: "critical",
};

/** Read-only: license changes and renewals are platform operations, never made here. */
export function EntitlementsPanel() {
  const query = useScopedQuery("admin/entitlements/", tenantEntitlements, { level: "organization", retry: false });
  if (query.isPending) return <Skeleton className="h-48" />;
  if (query.error) return <ErrorState error={query.error} subject="license entitlements" onRetry={() => void query.refetch()} />;
  const data = query.data;
  return <Card>
    <CardHeader><CardTitle className="flex items-center gap-2"><KeyRound className="size-4" />License and protocols</CardTitle></CardHeader>
    <CardContent className="space-y-4">
      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        <div><dt className="text-xs text-muted-foreground">License state</dt>
          <dd><Badge tone={STATE_TONE[data.license_state]} data-testid="license-state">{humanize(data.license_state)}</Badge></dd></div>
        <div><dt className="text-xs text-muted-foreground">Expires</dt><dd>{data.expires_at ? formatDateTime(data.expires_at) : "No trusted license"}</dd></div>
        <div><dt className="text-xs text-muted-foreground">Grace period after expiry</dt><dd>{data.grace_days} days</dd></div>
      </dl>
      <table className="w-full text-sm" aria-label="Protocol entitlements">
        <thead className="text-left text-xs text-muted-foreground"><tr>
          <th className="py-1 font-medium">Protocol</th><th className="py-1 font-medium">Licensed</th>
          <th className="py-1 font-medium">Enabled for tenant</th><th className="py-1 font-medium">Status</th></tr></thead>
        <tbody>{data.protocols.map((row) => <tr key={row.protocol} className="border-t border-border">
          <th scope="row" className="py-1.5 text-left font-medium">{PROTOCOL_LABELS[row.protocol] ?? row.protocol}</th>
          <td>{row.licensed ? "Yes" : "No"}</td><td>{row.selected ? "Yes" : "No"}</td>
          <td><Badge tone={row.active ? "success" : "neutral"}>{protocolReason(row, data.license_state)}</Badge></td>
        </tr>)}</tbody>
      </table>
      <p className="text-xs text-muted-foreground">Permitted now: {data.permitted_operations.map(humanize).join(", ")}.
        License installation and renewal are platform operations.</p>
    </CardContent></Card>;
}
