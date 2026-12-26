"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BellRing, Check, CheckCheck, Loader2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNames } from "@/components/dashboard/use-names";
import { DataTable, FilterChips, SearchInput, type Column } from "@/components/data/data-table";
import { PageHeader } from "@/components/shell/page-header";
import { Badge, StatusDot, type Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { alert as alertSchema, alertEvents, alertFeed, type Alert } from "@/lib/api/schemas";
import { formatDateTime, formatValue, humanize } from "@/lib/format";
import { shortId } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

export const severityTone = (severity: string): Tone => severity === "CRITICAL" ? "critical" : severity === "WARNING" || severity === "HIGH" ? "warning" : "info";
const statusTone = (status: string): Tone => status === "ACTIVE" || status === "TRIGGERED" ? "critical" : status === "ACKNOWLEDGED" ? "warning" : status === "RESOLVED" ? "success" : "neutral";

function AlertDetail({ alert, onClose }: { alert: Alert; onClose: () => void }) {
  const { scope } = useWorkspace();
  const queryClient = useQueryClient();
  const events = useScopedQuery(`alerts/instances/${alert.id}/events/`, alertEvents);
  const [error, setError] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: (action: "acknowledge" | "resolve") => apiPost(`alerts/instances/${alert.id}/`, { action }, alertSchema, { headers: scopeHeaders(scope) }),
    onSuccess: () => queryClient.invalidateQueries({ predicate: (q) => typeof q.queryKey[6] === "string" && (q.queryKey[6] as string).startsWith("alerts/") }),
    onError: (e) => setError(e instanceof ApiError ? e.message : "The action failed."),
  });
  const current = act.data ?? alert;
  return <Sheet open onOpenChange={(open) => !open && onClose()}>
    <SheetContent title={current.title} description={`Alert ${shortId(current.id)} · first triggered ${formatDateTime(current.first_triggered_at)}`}>
      <div className="space-y-5 p-5">
        <div className="flex flex-wrap gap-2"><Badge tone={severityTone(current.severity)}>{humanize(current.severity)}</Badge>
          <Badge tone={statusTone(current.status)}>{humanize(current.status)}</Badge></div>
        <dl className="grid grid-cols-2 gap-3 text-xs">
          {[["Last triggered", formatDateTime(current.last_triggered_at)], ["Acknowledged", formatDateTime(current.acknowledged_at)],
            ["Resolved", formatDateTime(current.resolved_at)], ["Rule", shortId(current.rule)]].map(([k, v]) =>
            <div key={k}><dt className="text-muted-foreground">{k}</dt><dd className="mt-0.5 font-medium">{v}</dd></div>)}
        </dl>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={!!current.acknowledged_at || !!current.resolved_at || act.isPending} onClick={() => act.mutate("acknowledge")}>
            {act.isPending && act.variables === "acknowledge" ? <Loader2 className="animate-spin" /> : <Check />}Acknowledge</Button>
          <Button size="sm" disabled={!!current.resolved_at || act.isPending} onClick={() => act.mutate("resolve")}>
            {act.isPending && act.variables === "resolve" ? <Loader2 className="animate-spin" /> : <CheckCheck />}Resolve</Button>
        </div>
        {error && <p role="alert" className="text-xs text-critical">{error}</p>}
        <section><h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">Event history</h3>
          {events.isPending ? <Skeleton className="h-24" /> : events.error ? <ErrorState compact error={events.error} subject="the event history" />
            : <ol className="space-y-2 border-l border-border pl-4">{events.data.results.map((event, i) => <li key={i} className="relative text-xs">
              <span className="absolute -left-[1.3rem] top-1 size-2 rounded-full bg-primary" />
              <p className="font-medium">{humanize(event.event)}</p>
              <p className="text-muted-foreground">{formatDateTime(event.at)} · {event.numeric_value !== null ? formatValue(event.numeric_value) : event.state_value || "no value"}</p></li>)}
              {events.data.truncated && <li className="text-xs text-muted-foreground">Older events are not shown.</li>}</ol>}
        </section>
      </div>
    </SheetContent>
  </Sheet>;
}

export default function AlertsPage() {
  const [status, setStatus] = useState<"active" | "all">("active");
  const [severity, setSeverity] = useState<"all" | "CRITICAL" | "WARNING">("all");
  const [term, setTerm] = useState("");
  const [selected, setSelected] = useState<Alert | null>(null);
  const query = useScopedQuery("alerts/feed/", alertFeed, { query: { active_only: status === "active" ? "true" : undefined,
    severity: severity === "all" ? undefined : severity }, refetchInterval: 60_000 });
  const names = useNames();
  const rows = useMemo(() => query.data?.results.filter((row) => (!term || `${row.title} ${names(row.device ?? "") ?? ""}`.toLowerCase().includes(term.toLowerCase()))), [query.data, term, names]);
  const columns: Column<Alert>[] = [
    { id: "severity", header: "Severity", cell: (r) => <span className="flex items-center gap-2"><StatusDot tone={severityTone(r.severity)} />{humanize(r.severity)}</span> },
    { id: "title", header: "Alert", cell: (r) => <span className="font-medium">{r.title}</span>, hideable: false },
    { id: "device", header: "Device", cell: (r) => r.device ? names(r.device) ?? shortId(r.device) : "—" },
    { id: "site", header: "Site", cell: (r) => r.site ? names(r.site) ?? shortId(r.site) : "—" },
    { id: "status", header: "Status", cell: (r) => <Badge tone={statusTone(r.status)}>{humanize(r.status)}</Badge> },
    { id: "last", header: "Last triggered", cell: (r) => <span className="text-muted-foreground">{formatDateTime(r.last_triggered_at)}</span> },
  ];
  return <div>
    <PageHeader title="Alarms & Events" description="Alerts for devices you are authorized to read in the selected scope. Acknowledge and resolve actions are authorized by the service." />
    <DataTable caption="Alerts" columns={columns} rows={rows} rowKey={(r) => r.id} pending={query.isPending} error={query.error}
      onRetry={() => query.refetch()} onRowClick={setSelected}
      empty={<div className="py-8 text-center text-sm text-muted-foreground"><BellRing className="mx-auto mb-2 size-5" />No alerts match the current filters.</div>}
      toolbar={<><SearchInput value={term} onChange={setTerm} placeholder="Search alerts…" label="Search alerts" />
        <FilterChips label="Status" value={status} onChange={setStatus} options={[{ value: "active", label: "Active" }, { value: "all", label: "All" }]} />
        <FilterChips label="Severity" value={severity} onChange={setSeverity} options={[{ value: "all", label: "Any severity" }, { value: "CRITICAL", label: "Critical" }, { value: "WARNING", label: "Warning" }]} /></>} />
    {query.data && <p className="mt-2 text-xs text-muted-foreground">{query.data.truncated
      ? `Showing the newest ${query.data.results.length} of ${query.data.total.toLocaleString()} alerts from the last 7 days; narrow the scope or filters to see more.`
      : `${query.data.total.toLocaleString()} alert${query.data.total === 1 ? "" : "s"} from the last 7 days.`}</p>}
    {selected && <AlertDetail alert={selected} onClose={() => setSelected(null)} />}
  </div>;
}
