"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download, History, Loader2, Play } from "lucide-react";
import { useMemo, useState } from "react";
import { z } from "zod";
import { useDebounced } from "@/components/data/data-table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { FieldError, Input, Label, NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, StateMessage } from "@/components/ui/states";
import { apiDownload, apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { metricBindingPage, myReportRuns, reportReceipt, reportRun, type ReportDefinition } from "@/lib/api/schemas";
import { formatDateTime, humanize } from "@/lib/format";
import { RANGE_PRESETS } from "@/lib/range";
import { ACTIVE_RUN_STATES, buildReportParameters, editableParameters, parameterLabel, takesMeasurement } from "@/lib/reports";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

function useDownload() {
  const { scope } = useWorkspace();
  const [error, setError] = useState<string | null>(null);
  const download = async (artifact: string, format: string) => {
    setError(null);
    try { await apiDownload(`reports/artifacts/${artifact}/`, scopeHeaders(scope, "organization"), `report.${format.toLowerCase()}`); }
    catch (failure) { setError(failure instanceof ApiError ? failure.message : "The download failed."); }
  };
  return { download, error };
}

function MeasurementPicker({ value, onChange }: { value: string; onChange: (device: string, metric: string) => void }) {
  const bindings = useScopedQuery("metric-bindings/", metricBindingPage, { level: "organization", retry: false, staleTime: 60_000 });
  if (bindings.isPending) return <Skeleton className="h-9" />;
  if (bindings.error) return <ErrorState compact error={bindings.error} subject="measurements" />;
  const readable = bindings.data.results.filter((row) => row.widget_kinds.some((kind) => ["line", "bar", "area", "table"].includes(kind)));
  return <NativeSelect id="r-measurement" aria-label="Measurement" value={value}
    onChange={(event) => { const [device = "", metric = ""] = event.target.value.split(":"); onChange(device, metric); }}>
    <option value="">Select a measurement…</option>
    {readable.map((row) => <option key={`${row.device.id}:${row.metric.id}`} value={`${row.device.id}:${row.metric.id}`}>
      {row.device.name} · {row.metric.name}{row.metric.unit ? ` (${row.metric.unit})` : ""}</option>)}
  </NativeSelect>;
}

const rollupRevisions = z.object({
  results: z.array(z.object({ id: z.uuid(), code: z.string(), revision: z.number().int(), utility: z.string() })),
});

function RollupRevisionPicker({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim());
  const revisions = useScopedQuery("reports/rollup-revisions/", rollupRevisions, {
    level: "organization", retry: false, query: q ? { q } : undefined,
  });
  if (revisions.error?.notFound) {
    return <Input id="r-revision" value={value} placeholder="Revision UUID" onChange={(event) => onChange(event.target.value)} />;
  }
  return <>
    <div><Label htmlFor="r-revision-search">Filter revisions by code</Label>
      <Input id="r-revision-search" value={search} maxLength={64} onChange={(event) => {
        onChange("");
        setSearch(event.target.value);
      }} /></div>
    {revisions.isPending ? <Skeleton className="h-9" /> : revisions.error ?
      <ErrorState compact error={revisions.error} subject="rollup revisions" /> :
      <NativeSelect id="r-revision" value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{revisions.data.results.length ? "Choose a revision" : "No authorized revisions found"}</option>
        {revisions.data.results.map((item) => <option key={item.id} value={item.id}>
          {item.code} · Revision {item.revision} · {humanize(item.utility)}
        </option>)}
      </NativeSelect>}
  </>;
}

/** Report generation from discovered definitions (UI-10): parameters, progress and download. */
export function ReportRunner({ definitions }: { definitions: ReportDefinition[] }) {
  const { scope, period, range } = useWorkspace();
  const client = useQueryClient();
  const [chosen, setChosen] = useState(definitions[0]?.id ?? "");
  const definition = definitions.find((item) => item.id === chosen);
  const [values, setValues] = useState<Record<string, string>>({});
  const [format, setFormat] = useState("");
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [run, setRun] = useState<string | null>(null);
  const { download, error: downloadError } = useDownload();
  const outputFormat = definition && definition.allowed_formats.includes(format) ? format : definition?.default_format ?? "";
  const start = useMutation({
    mutationFn: (parameters: Record<string, string>) => apiPost("reports/runs/", {
      definition_id: chosen, output_format: outputFormat, parameters,
    }, reportReceipt, { headers: scopeHeaders(scope, "organization") }),
    onSuccess: (receipt) => { setRun(receipt.id); void client.invalidateQueries({ predicate: (q) => q.queryKey.includes("reports/runs/mine/") }); },
  });
  const progress = useScopedQuery(run ? `reports/runs/${run}/` : null, reportRun, {
    level: "organization", refetchInterval: (query) => (query.state.data && !ACTIVE_RUN_STATES.has(query.state.data.run_state) ? false : 3000),
  });
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!definition) return;
    const built = buildReportParameters(definition, values, period);
    setProblems(built.problems);
    if (!Object.keys(built.problems).length) start.mutate(built.parameters);
  };
  const fields = definition ? editableParameters(definition) : [];
  const measured = definition ? takesMeasurement(definition) : false;
  return <Card><CardHeader><CardTitle>Run a report</CardTitle></CardHeader><CardContent>
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2" noValidate>
      <div className="space-y-1 sm:col-span-2"><Label htmlFor="r-definition">Report</Label>
        <NativeSelect id="r-definition" value={chosen} onChange={(e) => { setChosen(e.target.value); setValues({}); setProblems({}); setRun(null); }}>
          {definitions.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</NativeSelect>
        {definition?.description && <p className="text-xs text-muted-foreground">{definition.description}</p>}</div>
      <div className="space-y-1"><Label htmlFor="r-format">Format</Label>
        <NativeSelect id="r-format" value={outputFormat} onChange={(e) => setFormat(e.target.value)}>
          {definition?.allowed_formats.map((item) => <option key={item} value={item}>{item}</option>)}</NativeSelect></div>
      {definition?.requires_period && <div className="space-y-1"><Label>Period</Label>
        <p className="flex h-9 items-center text-sm text-muted-foreground">{RANGE_PRESETS.find((p) => p.value === range)?.label} (top bar)</p></div>}
      {measured && <div className="space-y-1 sm:col-span-2"><Label htmlFor="r-measurement">Measurement</Label>
        <MeasurementPicker value={values.device ? `${values.device}:${values.metric}` : ""}
          onChange={(device, metric) => setValues((current) => ({ ...current, device, metric }))} />
        <FieldError>{problems.device ?? problems.metric}</FieldError></div>}
      {fields.filter((field) => !(measured && (field.key === "device" || field.key === "metric"))).map((field) =>
        <div key={field.key} className="space-y-1"><Label htmlFor={`r-${field.key}`}>{parameterLabel(field)}{field.required ? "" : " (optional)"}</Label>
          {field.key === "revision" && definition?.data_source.toLowerCase() === "utility" ?
            <RollupRevisionPicker key={chosen} value={values.revision ?? ""}
              onChange={(revision) => setValues((current) => ({ ...current, revision }))} /> :
            <Input id={`r-${field.key}`} className="text-xs" value={values[field.key] ?? ""} placeholder={field.data_type}
              onChange={(e) => setValues((current) => ({ ...current, [field.key]: e.target.value }))} />}
          <FieldError>{problems[field.key]}</FieldError></div>)}
      <div className="sm:col-span-2"><Button type="submit" disabled={start.isPending || !definition}>
        {start.isPending ? <Loader2 className="animate-spin" /> : <Play />}Run report</Button></div>
      {start.error && <p role="alert" className="text-xs text-critical sm:col-span-2">{start.error instanceof ApiError ? start.error.message : "The report could not be started."}</p>}
    </form>
    {run && <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-3">
      {progress.data ? <><Badge tone={progress.data.run_state === "SUCCEEDED" ? "success" : progress.data.run_state === "FAILED" ? "critical" : "info"}>
        {ACTIVE_RUN_STATES.has(progress.data.run_state) && <Loader2 className="animate-spin" />}{humanize(progress.data.run_state)}</Badge>
        {progress.data.artifact_id && <Button size="sm" onClick={() => download(progress.data.artifact_id!, progress.data.output_format)}><Download />Download {progress.data.output_format}</Button>}</>
        : progress.error ? <p className="text-sm text-critical">{progress.error.message}</p> : <Loader2 className="size-4 animate-spin" />}
      {downloadError && <p role="alert" className="w-full text-xs text-critical">{downloadError}</p>}
    </div>}
  </CardContent></Card>;
}

/** The signed-in user's own recent runs; downloads are re-authorized by the service. */
export function ReportHistory() {
  const runs = useScopedQuery("reports/runs/mine/", myReportRuns, {
    level: "organization", retry: false,
    refetchInterval: (query) => (query.state.data?.results.some((r) => ACTIVE_RUN_STATES.has(r.run_state)) ? 5000 : false),
  });
  const { download, error } = useDownload();
  const rows = useMemo(() => runs.data?.results ?? [], [runs.data]);
  return <Card><CardHeader><CardTitle>Your recent reports</CardTitle></CardHeader><CardContent>
    {runs.isPending ? <Skeleton className="h-24" />
      : runs.error ? <ErrorState compact error={runs.error} subject="report history" />
      : !rows.length ? <StateMessage compact icon={History} title="No reports yet">Reports you run appear here.</StateMessage>
      : <ul className="divide-y divide-border text-sm">{rows.map((row) => <li key={row.id} className="flex flex-wrap items-center gap-2 py-2">
          <span className="font-medium">{row.definition.name}</span>
          <Badge tone={row.run_state === "SUCCEEDED" ? "success" : row.run_state === "FAILED" ? "critical" : "info"}>{humanize(row.run_state)}</Badge>
          <span className="text-xs text-muted-foreground">{formatDateTime(row.requested_at)}{row.row_count !== null ? ` · ${row.row_count} rows` : ""}{row.error_code ? ` · ${row.error_code}` : ""}</span>
          {row.artifact_id && <Button size="sm" variant="outline" className="ml-auto" onClick={() => download(row.artifact_id!, row.output_format)}><Download />{row.output_format}</Button>}
        </li>)}</ul>}
    {error && <p role="alert" className="mt-2 text-xs text-critical">{error}</p>}
  </CardContent></Card>;
}
