"use client";

import { Cpu } from "lucide-react";
import { useState } from "react";
import { DataTable, FilterChips, ordering, SearchInput, useDebounced, type Column, type Sort } from "@/components/data/data-table";
import { PageHeader } from "@/components/shell/page-header";
import { Badge, type Tone } from "@/components/ui/badge";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { devicePage, type Device } from "@/lib/api/schemas";
import { formatDateTime, humanize } from "@/lib/format";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const PAGE = 25;
const statusTone = (status?: string): Tone => status === "ACTIVE" ? "success" : status === "MAINTENANCE" ? "warning" : status === "RETIRED" ? "neutral" : "info";

export default function DevicesPage() {
  const { selection } = useWorkspace();
  const [page, setPage] = useState(1);
  const [term, setTerm] = useState("");
  const [status, setStatus] = useState<"" | "ACTIVE" | "MAINTENANCE" | "UNKNOWN" | "RETIRED">("");
  const [sort, setSort] = useState<Sort>({ field: "name", direction: "asc" });
  const [selected, setSelected] = useState<Device | null>(null);
  const search = useDebounced(term);
  const query = useScopedQuery("devices/", devicePage, {
    query: { page, page_size: PAGE, search: search || undefined, status: status || undefined, ordering: ordering(sort),
      site__public_id: selection.site, location__public_id: selection.location },
    placeholderData: (previous) => previous,
  });
  const columns: Column<Device>[] = [
    { id: "name", header: "Device", sortField: "name", hideable: false, cell: (r) => <div><p className="font-medium">{r.name}</p><p className="text-xs text-muted-foreground">{r.code}</p></div> },
    { id: "model", header: "Model", cell: (r) => r.model_name },
    { id: "site", header: "Site", cell: (r) => r.site_name },
    { id: "location", header: "Location", cell: (r) => r.location_name || "—" },
    { id: "status", header: "Status", sortField: "status", cell: (r) => <Badge tone={statusTone(r.status)}>{humanize(r.status ?? "UNKNOWN")}</Badge> },
    { id: "seen", header: "Last seen", sortField: "last_seen_at", cell: (r) => <span className="text-muted-foreground">{formatDateTime(r.last_seen_at)}</span> },
  ];
  const reset = <T,>(set: (v: T) => void) => (value: T) => { set(value); setPage(1); };
  return <div>
    <PageHeader title="Devices & Meters" description="Controllers, gateways, meters and sensors readable in the selected scope." />
    <DataTable caption="Devices" columns={columns} rows={query.data?.results} rowKey={(r) => r.public_id} pending={query.isPending} error={query.error}
      onRetry={() => query.refetch()} sort={sort} onSort={reset(setSort)} onRowClick={setSelected}
      page={page} pageSize={PAGE} total={query.data?.count} hasNext={!!query.data?.next} onPage={setPage}
      empty={<div className="py-8 text-center text-sm text-muted-foreground"><Cpu className="mx-auto mb-2 size-5" />No devices match.</div>}
      toolbar={<><SearchInput value={term} onChange={reset(setTerm)} placeholder="Search devices…" label="Search devices" />
        <FilterChips label="Status" value={status} onChange={reset(setStatus)} options={[{ value: "", label: "All" }, { value: "ACTIVE", label: "Active" },
          { value: "MAINTENANCE", label: "Maintenance" }, { value: "UNKNOWN", label: "Unknown" }, { value: "RETIRED", label: "Retired" }]} /></>} />
    {selected && <Sheet open onOpenChange={(open) => !open && setSelected(null)}>
      <SheetContent title={selected.name} description={selected.code}>
        <dl className="grid grid-cols-2 gap-4 p-5 text-sm">
          {[["Model", selected.model_name], ["Status", humanize(selected.status ?? "UNKNOWN")], ["Site", selected.site_name],
            ["Location", selected.location_name || "—"], ["Serial number", selected.serial_number || "—"], ["Last seen", formatDateTime(selected.last_seen_at)]].map(([k, v]) =>
            <div key={k}><dt className="text-xs text-muted-foreground">{k}</dt><dd className="mt-0.5 font-medium">{v}</dd></div>)}
        </dl>
      </SheetContent>
    </Sheet>}
  </div>;
}
