"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { Download, FileText, Loader2, Play } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { FieldError, Input, Label, NativeSelect } from "@/components/ui/input";
import { StateMessage } from "@/components/ui/states";
import { apiDownload, apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { reportDefinitions, reportReceipt, reportRun } from "@/lib/api/schemas";
import { ReportHistory, ReportRunner } from "@/components/pages/report-runner";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { humanize } from "@/lib/format";
import { RANGE_PRESETS } from "@/lib/range";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const uuid = z.uuid("Enter a valid identifier.");
const schema = z.object({
  definition_id: uuid, output_format: z.enum(["CSV", "XLSX", "PDF"]),
  device: z.union([z.literal(""), uuid]), metric: z.union([z.literal(""), uuid]), revision: z.union([z.literal(""), uuid]),
}).refine((v) => !v.device === !v.metric, { message: "Enter both a device and a measurement, or neither.", path: ["metric"] });

/** Declared report parameters; the period comes from the top bar and is sent whenever a subject is given. */
function parameters(values: z.infer<typeof schema>, period: { start: string; end: string }) {
  const subject = {
    ...(values.device ? { device: values.device, metric: values.metric } : {}),
    ...(values.revision ? { revision: values.revision } : {}),
  };
  return Object.keys(subject).length ? { ...subject, start: period.start, end: period.end } : {};
}
const ACTIVE = new Set(["PENDING", "QUEUED", "RUNNING"]);

/** Reports run in organization-wide context; artifacts download privately through the authenticated proxy. */
export default function ReportsPage() {
  const { selection } = useWorkspace();
  const definitions = useScopedQuery(selection.site ? null : "reports/definitions/", reportDefinitions, { level: "organization", retry: false, staleTime: 60_000 });
  if (selection.site) return <StateMessage icon={FileText} title="Reports run at organization level">Select the whole organization in the workspace selector to run reports.</StateMessage>;
  const header = <PageHeader title="Reports & Exports" description="Run a provisioned report definition and download its private artifact. Access and expiry are checked by the service on every download." />;
  if (definitions.isPending) return <div className="space-y-4">{header}<Skeleton className="h-48" /></div>;
  // A service without report discovery (UI-10 switched off) answers 404: keep the identifier form.
  if (definitions.error instanceof ApiError && definitions.error.status === 404) return <div className="space-y-4">{header}<ManualReportForm /></div>;
  if (definitions.error) return <div className="space-y-4">{header}<ErrorState error={definitions.error} subject="report definitions" /></div>;
  return <div className="space-y-4">{header}
    {definitions.data.results.length ? <ReportRunner definitions={definitions.data.results} />
      : <StateMessage icon={FileText} title="No reports available">No report definition is provisioned for this organization, or you may not run organization reports.</StateMessage>}
    <ReportHistory />
  </div>;
}

/** Fallback for services without report discovery: enter provisioned identifiers directly. */
function ManualReportForm() {
  const { scope, period, range } = useWorkspace();
  const [run, setRun] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema), defaultValues: { definition_id: "", output_format: "CSV", device: "", metric: "", revision: "" } });
  const start = useMutation({
    mutationFn: (values: z.infer<typeof schema>) => apiPost("reports/runs/", {
      definition_id: values.definition_id, output_format: values.output_format,
      parameters: parameters(values, period),
    }, reportReceipt, { headers: scopeHeaders(scope, "organization") }),
    onSuccess: (receipt) => setRun(receipt.id),
  });
  const progress = useScopedQuery(run ? `reports/runs/${run}/` : null, reportRun, {
    level: "organization", refetchInterval: (query) => (query.state.data && !ACTIVE.has(query.state.data.run_state) ? false : 3000),
  });
  const download = async () => {
    if (!progress.data?.artifact_id) return;
    setDownloadError(null);
    try { await apiDownload(`reports/artifacts/${progress.data.artifact_id}/`, scopeHeaders(scope, "organization"), `report.${progress.data.output_format.toLowerCase()}`); }
    catch (error) { setDownloadError(error instanceof ApiError ? error.message : "The download failed."); }
  };
  return <div className="space-y-4">
    <Card><CardHeader><CardTitle>Run a report</CardTitle></CardHeader>
      <CardContent><form onSubmit={form.handleSubmit((v) => start.mutate(v))} className="grid gap-3 sm:grid-cols-2" noValidate>
        <div className="space-y-1 sm:col-span-2"><Label htmlFor="r-def">Report definition</Label>
          <Input id="r-def" className="font-mono text-xs" placeholder="Definition identifier" {...form.register("definition_id")} />
          <FieldError>{form.formState.errors.definition_id?.message}</FieldError></div>
        <div className="space-y-1"><Label htmlFor="r-fmt">Format</Label><NativeSelect id="r-fmt" {...form.register("output_format")}>
          <option value="CSV">CSV</option><option value="XLSX">Excel</option><option value="PDF">PDF</option></NativeSelect></div>
        <div className="space-y-1"><Label>Period</Label><p className="flex h-9 items-center text-sm text-muted-foreground">{RANGE_PRESETS.find((p) => p.value === range)?.label} (top bar)</p></div>
        <div className="space-y-1"><Label htmlFor="r-dev">Device (for history reports)</Label><Input id="r-dev" className="font-mono text-xs" {...form.register("device")} />
          <FieldError>{form.formState.errors.device?.message}</FieldError></div>
        <div className="space-y-1"><Label htmlFor="r-met">Measurement (for history reports)</Label><Input id="r-met" className="font-mono text-xs" {...form.register("metric")} />
          <FieldError>{form.formState.errors.metric?.message}</FieldError></div>
        <div className="space-y-1 sm:col-span-2"><Label htmlFor="r-rev">Rollup revision (for utility period reports)</Label><Input id="r-rev" className="font-mono text-xs" {...form.register("revision")} />
          <FieldError>{form.formState.errors.revision?.message}</FieldError></div>
        <div className="sm:col-span-2"><Button type="submit" disabled={start.isPending}>{start.isPending ? <Loader2 className="animate-spin" /> : <Play />}Run report</Button></div>
        {start.error && <p role="alert" className="text-xs text-critical sm:col-span-2">{start.error instanceof ApiError ? start.error.message : "The report could not be started."}</p>}
      </form></CardContent></Card>
    {run && <Card><CardHeader><CardTitle>Run status</CardTitle></CardHeader><CardContent className="flex flex-wrap items-center gap-3">
      {progress.data ? <><Badge tone={progress.data.run_state === "SUCCEEDED" ? "success" : progress.data.run_state === "FAILED" ? "critical" : "info"}>
        {ACTIVE.has(progress.data.run_state) && <Loader2 className="animate-spin" />}{humanize(progress.data.run_state)}</Badge>
        {progress.data.artifact_id && <Button size="sm" onClick={download}><Download />Download {progress.data.output_format}</Button>}</>
        : progress.error ? <p className="text-sm text-critical">{progress.error.message}</p> : <Loader2 className="size-4 animate-spin" />}
      {downloadError && <p role="alert" className="w-full text-xs text-critical">{downloadError}</p>}
    </CardContent></Card>}
  </div>;
}
