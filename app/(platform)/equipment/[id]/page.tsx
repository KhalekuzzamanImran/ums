"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Factory, Loader2, Plus, Wrench } from "lucide-react";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { FieldError, Input, Label, NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, StateMessage } from "@/components/ui/states";
import { apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { equipmentDetail, equipmentRoles, workOrders } from "@/lib/api/schemas";
import { formatDateTime, formatValue, humanize } from "@/lib/format";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const UUID = /^[0-9a-f-]{36}$/i;
const runtime = z.object({ runtime_seconds: z.string().nullable(), availability_percent: z.string().nullable(), completeness: z.string() });
const orderSchema = z.object({
  title: z.string().trim().min(3, "Describe the work in at least 3 characters.").max(180),
  priority: z.enum(["LOW", "NORMAL", "HIGH", "CRITICAL"]),
  due_at: z.string().min(1, "Choose a due date."),
});

function RuntimeCard({ asset, role }: { asset: string; role: string }) {
  const { period } = useWorkspace();
  const query = useScopedQuery(`equipment/assets/${asset}/analytics/runtime/`, runtime, { query: { role, start: period.start, end: period.end }, retry: false });
  return <div className="rounded-md border border-border p-3">
    <p className="text-xs text-muted-foreground">{humanize(role)} runtime</p>
    {query.isPending ? <Skeleton className="mt-1 h-6" /> : query.error ? <p className="text-xs text-muted-foreground">Not available for this role.</p>
      : <><p className="tabular text-lg font-semibold">{formatValue(query.data.runtime_seconds, "s") ?? "No data"}</p>
        <p className="text-xs text-muted-foreground">Availability {formatValue(query.data.availability_percent, "%") ?? "unavailable"} · {humanize(query.data.completeness)}</p></>}
  </div>;
}

function WorkOrders({ asset }: { asset: string }) {
  const { scope } = useWorkspace();
  const queryClient = useQueryClient();
  const query = useScopedQuery("maintenance/work-orders/", workOrders, { query: { asset }, retry: false });
  const [open, setOpen] = useState(false);
  const form = useForm<z.infer<typeof orderSchema>>({ resolver: zodResolver(orderSchema), defaultValues: { title: "", priority: "NORMAL", due_at: "" } });
  const create = useMutation({
    mutationFn: (values: z.infer<typeof orderSchema>) => apiPost("maintenance/work-orders/", { asset, title: values.title, priority: values.priority,
      due_at: new Date(values.due_at).toISOString() }, z.object({ id: z.string() }), { headers: scopeHeaders(scope) }),
    onSuccess: () => { form.reset(); setOpen(false); void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[6] === "maintenance/work-orders/" }); },
  });
  if (query.error instanceof ApiError && (query.error.notFound || query.error.forbidden)) return null;
  return <Card>
    <CardHeader><CardTitle className="flex items-center gap-2"><Wrench className="size-4" />Maintenance work orders</CardTitle>
      <Button size="sm" variant="outline" onClick={() => setOpen(!open)}><Plus />Corrective order</Button></CardHeader>
    <CardContent className="space-y-3">
      {open && <form onSubmit={form.handleSubmit((v) => create.mutate(v))} className="grid gap-3 rounded-md border border-border p-3 sm:grid-cols-3" noValidate>
        <div className="space-y-1 sm:col-span-3"><Label htmlFor="wo-title">Title</Label><Input id="wo-title" {...form.register("title")} />
          <FieldError>{form.formState.errors.title?.message}</FieldError></div>
        <div className="space-y-1"><Label htmlFor="wo-priority">Priority</Label><NativeSelect id="wo-priority" {...form.register("priority")}>
          {["LOW", "NORMAL", "HIGH", "CRITICAL"].map((p) => <option key={p} value={p}>{humanize(p)}</option>)}</NativeSelect></div>
        <div className="space-y-1"><Label htmlFor="wo-due">Due</Label><Input id="wo-due" type="datetime-local" {...form.register("due_at")} />
          <FieldError>{form.formState.errors.due_at?.message}</FieldError></div>
        <div className="flex items-end"><Button type="submit" disabled={create.isPending} className="w-full">{create.isPending && <Loader2 className="animate-spin" />}Create</Button></div>
        {create.error && <p role="alert" className="text-xs text-critical sm:col-span-3">{create.error instanceof ApiError ? create.error.message : "Not created."}</p>}
      </form>}
      {query.isPending ? <Skeleton className="h-16" /> : query.error ? <ErrorState compact error={query.error} subject="work orders" />
        : !query.data.results.length ? <p className="text-sm text-muted-foreground">No work orders for this equipment.</p>
        : <ul className="divide-y divide-border text-sm">{query.data.results.map((order) => <li key={order.id} className="flex items-center gap-2 py-2">
          <span className="min-w-0 flex-1 truncate font-medium">{order.title}</span>
          <Badge tone={order.priority === "CRITICAL" ? "critical" : order.priority === "HIGH" ? "warning" : "neutral"}>{humanize(order.priority)}</Badge>
          <Badge tone={order.status === "DONE" || order.status === "COMPLETED" ? "success" : "info"}>{humanize(order.status)}</Badge>
          <span className="text-xs text-muted-foreground">Due {formatDateTime(order.due_at)}</span></li>)}</ul>}
    </CardContent>
  </Card>;
}

export default function EquipmentPage() {
  const { id } = useParams<{ id: string }>();
  const valid = UUID.test(id);
  const detail = useScopedQuery(valid ? `equipment/assets/${id}/` : null, equipmentDetail);
  const roles = useScopedQuery(valid ? `equipment/assets/${id}/roles/` : null, equipmentRoles, { retry: false });
  if (!valid) return <StateMessage title="Unknown equipment">The equipment identifier is not valid.</StateMessage>;
  if (detail.isPending) return <Skeleton className="h-72" />;
  if (detail.error) return <ErrorState error={detail.error} onRetry={() => detail.refetch()} subject="this equipment" />;
  const d = detail.data;
  const stateRoles = (roles.data ?? []).filter((r) => r.unit === null);
  return <div className="space-y-4">
    <PageHeader eyebrow={humanize(d.equipment_kind)} title={d.system_name} description={`${humanize(d.utility)} system · template ${d.template}`}
      meta={<Badge tone={d.collection_active ? "success" : "warning"}>{d.collection_active ? "Collection active" : "Collection inactive"}</Badge>} />
    <div className="grid gap-4 lg:grid-cols-2">
      <Card><CardHeader><CardTitle className="flex items-center gap-2"><Factory className="size-4" />Configured measurement roles</CardTitle></CardHeader>
        <CardContent>{roles.isPending ? <Skeleton className="h-24" /> : roles.error ? <ErrorState compact error={roles.error} subject="role bindings" />
          : !roles.data.length ? <p className="text-sm text-muted-foreground">No readable role bindings.</p>
          : <ul className="divide-y divide-border text-sm">{roles.data.map((role) => <li key={role.role} className="flex justify-between gap-2 py-1.5">
            <span>{humanize(role.role)}</span><span className="text-muted-foreground">{role.unit ?? "state"}</span></li>)}</ul>}</CardContent></Card>
      <Card><CardHeader><CardTitle>Device measurements</CardTitle></CardHeader>
        <CardContent><ul className="divide-y divide-border text-sm">{d.measurements.map((m) => <li key={m.id} className="flex justify-between gap-2 py-1.5">
          <span>{m.code}</span><span className="text-muted-foreground">{humanize(m.semantic)}{m.unit ? ` · ${m.unit}` : ""}</span></li>)}</ul>
          {d.measurements_truncated && <p className="mt-2 text-xs text-muted-foreground">More measurements exist.</p>}</CardContent></Card>
    </div>
    {stateRoles.length > 0 && <Card><CardHeader><CardTitle>Runtime and availability</CardTitle></CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{stateRoles.map((role) => <RuntimeCard key={role.role} asset={d.id} role={role.role} />)}</CardContent></Card>}
    <WorkOrders asset={d.id} />
  </div>;
}
