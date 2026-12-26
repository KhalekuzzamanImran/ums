"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown, ArrowLeft, ArrowRight, ArrowUp, GripVertical, Loader2, Lock, Minus, Plus, RotateCcw, Save, Send, Settings2,
  Trash2, Undo2, X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import GridLayout, { useContainerWidth, type Layout } from "react-grid-layout";
import { useFieldArray, useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FieldError, Input, Label, NativeSelect } from "@/components/ui/input";
import { Dialog, Sheet, SheetContent } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, StateMessage } from "@/components/ui/states";
import { apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { metricBindingPage, revisionState, revisionSummary, type DashboardGroup, type Revision } from "@/lib/api/schemas";
import { GROUP_LABELS, type WidgetModel } from "@/lib/dashboard";
import {
  addWidget, applyLayout, cloneDefinition, compatibleKinds, editableGroups, existingBindings, layoutProblem, matchesPublished,
  removeWidget, sameDefinition, toLayout, updateWidget, type Definition, type DefinitionWidget, type LayoutItem,
} from "@/lib/editor";
import { formatDateTime, humanize } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";
import { WidgetCard } from "./widget-card";

const ROW = 76;
const KINDS_HELP: Record<string, string> = {
  kpi: "Latest value card", numeric: "Latest numeric value", status: "Operating state", gauge: "Gauge (needs thresholds or %)",
  line: "Line chart of recent readings", area: "Area chart of recent readings", bar: "Bar chart of recent readings", table: "Table of recent readings",
};

/* ---------- configuration drawer ---------- */
const configSchema = z.object({
  label: z.string().trim().min(1, "A label is required.").max(120, "Use at most 120 characters."),
  kind: z.string(),
  refresh_seconds: z.union([z.literal(""), z.coerce.number().int().min(5).max(86_400)]),
  time_range_hours: z.union([z.literal(""), z.coerce.number().int().min(1).max(744)]),
  decimals: z.union([z.literal(""), z.coerce.number().int().min(0).max(6)]),
  format: z.enum(["", "number", "percent", "duration", "state"]),
  thresholds: z.array(z.object({ value: z.coerce.number().refine(Number.isFinite, "Enter a number."), level: z.enum(["warning", "critical"]) })).max(5),
});
type ConfigValues = z.input<typeof configSchema>;

function ConfigDrawer({ widget, group, onClose, onApply }: {
  widget: DefinitionWidget | null; group: DashboardGroup; onClose: () => void;
  onApply: (changes: Parameters<typeof updateWidget>[4]) => void;
}) {
  const form = useForm<ConfigValues>({ resolver: zodResolver(configSchema) });
  const thresholds = useFieldArray({ control: form.control, name: "thresholds" });
  useEffect(() => {
    if (!widget) return;
    const display = widget.display ?? {};
    form.reset({
      label: widget.label, kind: String(widget.kind ?? ""),
      refresh_seconds: display.refresh_seconds ?? "", time_range_hours: display.time_range_hours ?? "",
      decimals: display.decimals ?? "", format: display.format ?? "", thresholds: display.thresholds ?? [],
    });
  }, [widget, form]);
  if (!widget) return null;
  const kinds = widget.kind ? compatibleKinds(group, String(widget.kind)) : [];
  const { errors } = form.formState;
  const submit = form.handleSubmit((raw) => {
    const values = configSchema.parse(raw);
    const optional = <T,>(value: T | "") => (value === "" ? undefined : value);
    onApply({
      label: values.label, kind: widget.kind ? values.kind : undefined,
      display: { refresh_seconds: optional(values.refresh_seconds), time_range_hours: optional(values.time_range_hours),
        decimals: optional(values.decimals), format: optional(values.format), thresholds: values.thresholds },
    });
    onClose();
  });
  return <Sheet open onOpenChange={(open) => !open && onClose()}>
    <SheetContent title="Configure widget" description={`${widget.code} · presentation settings only; values and units come from the service.`}>
      <form onSubmit={submit} className="space-y-4 p-5" noValidate>
        <div className="space-y-1.5"><Label htmlFor="cfg-label">Label</Label>
          <Input id="cfg-label" aria-invalid={!!errors.label} {...form.register("label")} /><FieldError>{errors.label?.message}</FieldError></div>
        {kinds.length > 1 && <div className="space-y-1.5"><Label htmlFor="cfg-kind">Visualization</Label>
          <NativeSelect id="cfg-kind" {...form.register("kind")}>{kinds.map((kind) => <option key={kind} value={kind}>{KINDS_HELP[kind] ?? humanize(kind)}</option>)}</NativeSelect>
          <p className="text-[11px] text-muted-foreground">Only visualizations valid for this binding are offered.</p></div>}
        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1.5"><Label htmlFor="cfg-refresh">Refresh (seconds)</Label>
            <Input id="cfg-refresh" inputMode="numeric" placeholder="Default" {...form.register("refresh_seconds")} />
            <FieldError>{errors.refresh_seconds && "Use 5–86,400 seconds."}</FieldError></div>
          <div className="space-y-1.5"><Label htmlFor="cfg-range">Time range (hours)</Label>
            <Input id="cfg-range" inputMode="numeric" placeholder="Default" {...form.register("time_range_hours")} />
            <FieldError>{errors.time_range_hours && "Use 1–744 hours."}</FieldError></div>
          <div className="space-y-1.5"><Label htmlFor="cfg-decimals">Decimals</Label>
            <Input id="cfg-decimals" inputMode="numeric" placeholder="Auto" {...form.register("decimals")} />
            <FieldError>{errors.decimals && "Use 0–6."}</FieldError></div>
          <div className="space-y-1.5"><Label htmlFor="cfg-format">Format</Label>
            <NativeSelect id="cfg-format" {...form.register("format")}>
              <option value="">Automatic</option><option value="number">Number</option><option value="percent">Percent</option>
              <option value="duration">Duration</option><option value="state">State</option></NativeSelect></div>
        </div>
        <fieldset className="space-y-2">
          <legend className="text-xs font-medium">Thresholds <span className="font-normal text-muted-foreground">(at or above, up to five)</span></legend>
          {thresholds.fields.map((field, index) => <div key={field.id} className="flex items-center gap-2">
            <Input aria-label={`Threshold ${index + 1} value`} inputMode="decimal" {...form.register(`thresholds.${index}.value`)} />
            <NativeSelect aria-label={`Threshold ${index + 1} level`} className="w-32" {...form.register(`thresholds.${index}.level`)}>
              <option value="warning">Warning</option><option value="critical">Critical</option></NativeSelect>
            <Button type="button" variant="ghost" size="icon-sm" aria-label={`Remove threshold ${index + 1}`} onClick={() => thresholds.remove(index)}><X /></Button>
          </div>)}
          {thresholds.fields.length < 5 && <Button type="button" variant="outline" size="sm" onClick={() => thresholds.append({ value: 0, level: "warning" })}><Plus />Add threshold</Button>}
        </fieldset>
        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit">Apply</Button></div>
      </form>
    </SheetContent>
  </Sheet>;
}

/* ---------- add widget dialog ---------- */
const addSchema = z.object({
  label: z.string().trim().min(1, "A label is required.").max(120),
  binding: z.string().min(1, "Choose a measurement."),
  kind: z.enum(["kpi", "numeric", "status", "gauge", "line", "area", "bar", "table"]),
});

type BindingOption = { device: string; metric: string; label: string; kinds: string[] | null };

/**
 * Readable measurements for the add-widget picker. Uses measurement discovery (UI-09), which
 * lists only bindings the signed-in user may read and the widget kinds their grants support.
 * While that route answers 404 it falls back to bindings already validated in this workspace.
 */
function useBindingOptions(definition: Definition, term: string, enabled: boolean) {
  const query = term.trim().length >= 1 ? { q: term.trim().slice(0, 100) } : undefined;
  const discovered = useScopedQuery(enabled ? "metric-bindings/" : null, metricBindingPage, {
    level: "organization", query, retry: false, staleTime: 60_000,
  });
  const legacy = discovered.error instanceof ApiError && discovered.error.notFound;
  const options = useMemo<BindingOption[] | null>(() => {
    if (legacy) return existingBindings(definition).map((item) => ({ ...item, kinds: null }));
    if (!discovered.data) return null;
    return discovered.data.results.filter((row) => row.widget_kinds.length).map((row) => ({
      device: row.device.id, metric: row.metric.id, kinds: row.widget_kinds,
      label: `${row.device.name} · ${row.metric.name}${row.metric.unit ? ` (${row.metric.unit})` : ""}`,
    }));
  }, [legacy, discovered.data, definition]);
  return { options, legacy, error: legacy ? null : discovered.error, hasMore: discovered.data?.has_next ?? false };
}

function AddWidgetDialog({ open, onOpenChange, definition, onAdd }: {
  open: boolean; onOpenChange: (open: boolean) => void; definition: Definition;
  onAdd: (input: { label: string; kind: string; device: string; metric: string }) => string | null;
}) {
  const [term, setTerm] = useState("");
  const { options, legacy, error, hasMore } = useBindingOptions(definition, term, open);
  const form = useForm<z.infer<typeof addSchema>>({ resolver: zodResolver(addSchema), defaultValues: { label: "", binding: "", kind: "line" } });
  const [problem, setProblem] = useState<string | null>(null);
  const watchedBinding = useWatch({ control: form.control, name: "binding" });
  const chosen = options?.find((item) => `${item.device}:${item.metric}` === watchedBinding);
  const kinds = Object.keys(KINDS_HELP).filter((kind) => !chosen?.kinds || chosen.kinds.includes(kind));
  const submit = form.handleSubmit((values) => {
    const binding = options?.find((item) => `${item.device}:${item.metric}` === values.binding);
    if (!binding) { setProblem("Choose a measurement from the list."); return; }
    if (binding.kinds && !binding.kinds.includes(values.kind)) { setProblem("Your access does not allow this visualization for that measurement."); return; }
    const failure = onAdd({ label: values.label, kind: values.kind, device: binding.device, metric: binding.metric });
    if (failure) setProblem(failure); else { form.reset(); setTerm(""); onOpenChange(false); }
  });
  return <Dialog open={open} onOpenChange={onOpenChange} title="Add widget"
    description={legacy
      ? "Measurement discovery is not enabled: new widgets reuse bindings already validated for this organization. The service re-validates every binding when you save."
      : "Only measurements you are authorized to read are listed. The service re-validates every binding when you save, and viewers only see widgets they may read."}>
    {error ? <ErrorState compact error={error} subject="measurements" />
      : options === null ? <Skeleton className="h-24" />
      : <form onSubmit={submit} className="space-y-3" noValidate>
        {!legacy && <div className="space-y-1.5"><Label htmlFor="add-search">Find a measurement</Label>
          <Input id="add-search" value={term} onChange={(e) => setTerm(e.target.value)} placeholder="Device or measurement name" /></div>}
        {options.length === 0 ? <StateMessage compact title="No readable measurements">
          {legacy ? "This workspace has no validated device measurement bindings yet. Bindings are created by platform onboarding."
            : term ? "No readable measurement matches this search." : "You cannot read any device measurements in this organization."}</StateMessage>
          : <div className="space-y-1.5"><Label htmlFor="add-binding">Measurement</Label>
            <NativeSelect id="add-binding" {...form.register("binding")}><option value="">Select a measurement…</option>
              {options.map((item) => <option key={`${item.device}:${item.metric}`} value={`${item.device}:${item.metric}`}>{item.label}</option>)}</NativeSelect>
            {hasMore && <p className="text-xs text-muted-foreground">More measurements match; refine the search to narrow the list.</p>}
            <FieldError>{form.formState.errors.binding?.message}</FieldError></div>}
        <div className="space-y-1.5"><Label htmlFor="add-kind">Visualization</Label>
          <NativeSelect id="add-kind" {...form.register("kind")}>{kinds.map((kind) => <option key={kind} value={kind}>{KINDS_HELP[kind]}</option>)}</NativeSelect></div>
        <div className="space-y-1.5"><Label htmlFor="add-label">Label</Label>
          <Input id="add-label" {...form.register("label")} /><FieldError>{form.formState.errors.label?.message}</FieldError></div>
        <FieldError>{problem ?? undefined}</FieldError>
        <div className="flex justify-end gap-2 pt-2"><Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" disabled={!options.length}><Plus />Add</Button></div>
      </form>}
  </Dialog>;
}

/* ---------- editor ---------- */
type Feedback = { tone: "success" | "critical" | "warning"; text: string } | null;

export function useRevisions() {
  return useScopedQuery("workspace/revisions/", revisionState, { level: "organization", retry: false, staleTime: 0 });
}

function publishedWidgets(revision: Revision | null, key: string, code: string) {
  const list = revision?.definition[key];
  const dashboard = Array.isArray(list) ? (list as { code: string; widgets: DefinitionWidget[] }[]).find((d) => d.code === code) : undefined;
  return new Map((dashboard?.widgets ?? []).map((widget) => [widget.code, widget]));
}

export function DashboardEditor({ code, onExit }: { code: string; onExit: () => void }) {
  const { scope, selection } = useWorkspace();
  const queryClient = useQueryClient();
  const revisions = useRevisions();
  const base = revisions.data?.latest ?? null;
  const published = revisions.data?.published ?? null;
  // The working copy is the loaded revision until the user edits it.
  const [edited, setDraft] = useState<Definition | null>(null);
  const loaded = useMemo(() => (revisions.data ? cloneDefinition(revisions.data.latest?.definition) : null), [revisions.data]);
  const draft = edited ?? loaded;
  const [groupKey, setGroupKey] = useState<string | null>(null);
  const [configuring, setConfiguring] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [conflict, setConflict] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<Feedback>(null);
  const { width, containerRef, mounted } = useContainerWidth();

  const groups = useMemo(() => (draft ? editableGroups(draft, code) : []), [draft, code]);
  const current = groups.find((entry) => entry.key === groupKey) ?? groups[0];
  const dirty = !!draft && !sameDefinition(draft, cloneDefinition(base?.definition));

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const save = useMutation({
    mutationFn: (publish: boolean) => apiPost("workspace/revisions/", {
      definition: draft, base_version: base?.version ?? null, publish,
    }, revisionSummary, { headers: scopeHeaders(scope, "organization") }),
    onSuccess: async (revision, publish) => {
      setFeedback({ tone: "success", text: publish ? `Published as version ${revision.version}.` : `Draft saved as version ${revision.version}. It is not visible to users until published.` });
      setDraft(cloneDefinition(revision.definition));
      await queryClient.invalidateQueries({ predicate: (query) => query.queryKey[0] === "ums" && query.queryKey[1] === scope.identity
        && query.queryKey[2] === scope.tenant && query.queryKey[3] === scope.organization
        && typeof query.queryKey[6] === "string" && (query.queryKey[6] as string).startsWith("workspace/") });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.conflict) {
        const latest = (error.details as { latest_version?: number } | undefined)?.latest_version ?? null;
        setConflict(latest ?? -1);
        return;
      }
      const details = error instanceof ApiError ? (error.details as { definition?: string[]; error?: { details?: unknown } } | undefined) : undefined;
      const message = details?.definition?.[0] ?? (error instanceof Error ? error.message : "The service rejected the change.");
      setFeedback({ tone: "critical", text: `Not saved: ${message}` });
    },
  });

  if (selection.site || selection.location) {
    return <StateMessage icon={Lock} title="Edit in organization context">Dashboards are edited for the whole organization. Select the organization in the workspace selector to edit.</StateMessage>;
  }
  if (revisions.isPending) return <Skeleton className="h-96" />;
  if (revisions.error) {
    if (revisions.error.forbidden || revisions.error.notFound) {
      return <StateMessage icon={Lock} tone="warning" title="Dashboard editing is not available"
        action={<Button variant="outline" size="sm" onClick={onExit}>Back to dashboard</Button>}>
        Editing requires platform administrator access in this tenant and an enabled workspace editor service.</StateMessage>;
    }
    return <ErrorState error={revisions.error} onRetry={() => revisions.refetch()} subject="workspace revisions" />;
  }
  if (!draft) return <Skeleton className="h-96" />;
  if (!current) {
    return <StateMessage title="This dashboard is not in the editable revision"
      action={<Button variant="outline" size="sm" onClick={onExit}>Back</Button>}>
      It may be generated from a template or exist only in a newer revision.</StateMessage>;
  }

  const live = publishedWidgets(published, current.key, code);
  const layout = toLayout(current.dashboard.widgets);
  const problem = layoutProblem(layout);
  const apply = (next: Definition) => { setDraft(next); setFeedback(null); };
  const move = (widget: string, dx: number, dy: number, dw: number, dh: number) => {
    const next = layout.map((item) => item.i === widget ? {
      ...item, x: Math.max(0, Math.min(12 - Math.max(1, item.w + dw), item.x + dx)), y: Math.max(0, item.y + dy),
      w: Math.max(1, Math.min(12 - item.x, item.w + dw)), h: Math.max(1, Math.min(100 - item.y, item.h + dh)),
    } : item);
    if (layoutProblem(next)) { setFeedback({ tone: "warning", text: "That position overlaps another widget or leaves the grid." }); return; }
    apply(applyLayout(draft, current.key, code, next));
  };
  const onLayout = (next: Layout) => {
    const items: LayoutItem[] = next.map(({ i, x, y, w, h }) => ({ i, x, y, w, h }));
    const changed = items.some((item) => { const old = layout.find((l) => l.i === item.i); return !old || old.x !== item.x || old.y !== item.y || old.w !== item.w || old.h !== item.h; });
    if (changed && !layoutProblem(items)) apply(applyLayout(draft, current.key, code, items));
  };
  const resetToPublished = () => {
    const publishedLayout = [...live.values()].map((w) => ({ i: w.code, x: w.x, y: w.y, w: w.width, h: w.height }));
    const merged = layout.map((item) => publishedLayout.find((p) => p.i === item.i) ?? item);
    if (layoutProblem(merged)) { setFeedback({ tone: "warning", text: "The published layout cannot be restored because new widgets overlap it." }); return; }
    apply(applyLayout(draft, current.key, code, merged));
  };
  const configured = current.dashboard.widgets.find((w) => w.code === configuring) ?? null;
  const toModel = (widget: DefinitionWidget): WidgetModel => ({ ...widget, group: current.group, dashboard: code,
    kind: current.group === "indicator-dashboards" ? "indicator" : String(widget.kind), device: widget.device as string | undefined,
    metric: widget.metric as string | undefined, asset: widget.asset as string | undefined, assets: widget.assets as string[] | undefined });

  return <div className="space-y-3">
    <div className="sticky top-14 z-20 -mx-4 flex flex-wrap items-center gap-2 border-b border-border bg-surface/95 px-4 py-2.5 backdrop-blur sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8">
      <Badge tone="accent">Editing</Badge>
      <span className="text-xs text-muted-foreground">
        {base ? <>Based on version {base.version} ({base.published_at ? "published" : "draft"}, {formatDateTime(base.created_at)})</> : "No saved revision yet"}
        {published && published.version !== base?.version && <> · Published version {published.version} remains live</>}
      </span>
      {dirty && <Badge tone="warning">Unsaved changes</Badge>}
      <div className="ml-auto flex flex-wrap items-center gap-1.5">
        {groups.length > 1 && <NativeSelect aria-label="Dashboard section" className="h-8 w-auto text-xs" value={current.key} onChange={(e) => setGroupKey(e.target.value)}>
          {groups.map((entry) => <option key={entry.key} value={entry.key}>{GROUP_LABELS[entry.group]}</option>)}</NativeSelect>}
        {current.group === "dashboards" && <Button size="sm" variant="outline" onClick={() => setAdding(true)}><Plus />Add widget</Button>}
        <Button size="sm" variant="outline" onClick={resetToPublished} disabled={!published}><RotateCcw />Reset layout</Button>
        <Button size="sm" variant="outline" onClick={() => { setDraft(cloneDefinition(base?.definition)); setFeedback(null); }} disabled={!dirty}><Undo2 />Discard</Button>
        <Button size="sm" variant="outline" onClick={() => save.mutate(false)} disabled={!dirty || !!problem || save.isPending}>
          {save.isPending && save.variables === false ? <Loader2 className="animate-spin" /> : <Save />}Save draft</Button>
        <Button size="sm" onClick={() => save.mutate(true)} disabled={!!problem || save.isPending}>
          {save.isPending && save.variables === true ? <Loader2 className="animate-spin" /> : <Send />}Publish</Button>
        <Button size="sm" variant="ghost" onClick={onExit} aria-label="Close editor"><X />Close</Button>
      </div>
    </div>
    {(feedback || problem) && <div role="status" className={cn("rounded-md border px-3 py-2 text-sm",
      (problem || feedback?.tone === "critical") ? "border-critical/30 bg-critical-soft text-critical"
        : feedback?.tone === "warning" ? "border-warning/30 bg-warning-soft text-warning" : "border-success/30 bg-success-soft text-success")}>
      {problem ?? feedback?.text}</div>}
    <p className="text-xs text-muted-foreground">Drag a widget by its handle and resize from its corner, or use the arrow controls on each widget. Widgets whose definition changed show their data after publication.</p>

    <div ref={containerRef} className="rounded-lg border border-dashed border-border-strong bg-surface-muted/40 p-1">
      {mounted && <GridLayout width={width} layout={layout} gridConfig={{ cols: 12, rowHeight: ROW, margin: [12, 12], containerPadding: [8, 8], maxRows: 100 }}
        dragConfig={{ enabled: width >= 640, handle: ".drag-handle" }} resizeConfig={{ enabled: width >= 640 }} onLayoutChange={onLayout}>
        {current.dashboard.widgets.map((widget) => {
          const isLive = matchesPublished(widget, live.get(widget.code));
          return <div key={widget.code} className="group/widget relative">
            <div className="absolute inset-x-0 top-0 z-10 flex items-center gap-0.5 rounded-t-lg border-b border-border bg-surface-raised/95 px-1 py-0.5 opacity-100 sm:opacity-0 sm:group-hover/widget:opacity-100 sm:group-focus-within/widget:opacity-100">
              <span className="drag-handle cursor-grab p-1 text-muted-foreground" aria-hidden><GripVertical className="size-3.5" /></span>
              <span className="min-w-0 flex-1 truncate text-[11px] font-medium">{widget.label}</span>
              {[[ArrowLeft, -1, 0, 0, 0, "Move left"], [ArrowRight, 1, 0, 0, 0, "Move right"], [ArrowUp, 0, -1, 0, 0, "Move up"], [ArrowDown, 0, 1, 0, 0, "Move down"],
                [Minus, 0, 0, -1, 0, "Narrower"], [Plus, 0, 0, 1, 0, "Wider"]].map(([Icon, dx, dy, dw, dh, label]) => {
                const I = Icon as typeof ArrowLeft;
                return <button key={label as string} type="button" aria-label={`${label} ${widget.label}`} title={label as string}
                  onClick={() => move(widget.code, dx as number, dy as number, dw as number, dh as number)}
                  className="rounded p-1 text-muted-foreground hover:bg-surface-muted hover:text-foreground"><I className="size-3.5" /></button>;
              })}
              <button type="button" aria-label={`Taller ${widget.label}`} title="Taller" onClick={() => move(widget.code, 0, 0, 0, 1)} className="rounded px-1 text-[10px] text-muted-foreground hover:bg-surface-muted">H+</button>
              <button type="button" aria-label={`Shorter ${widget.label}`} title="Shorter" onClick={() => move(widget.code, 0, 0, 0, -1)} className="rounded px-1 text-[10px] text-muted-foreground hover:bg-surface-muted">H−</button>
              <button type="button" aria-label={`Configure ${widget.label}`} onClick={() => setConfiguring(widget.code)} className="rounded p-1 text-muted-foreground hover:bg-surface-muted hover:text-foreground"><Settings2 className="size-3.5" /></button>
              <button type="button" aria-label={`Remove ${widget.label}`} onClick={() => setRemoving(widget.code)} className="rounded p-1 text-critical hover:bg-critical-soft"><Trash2 className="size-3.5" /></button>
            </div>
            {isLive ? <WidgetCard widget={toModel(widget)} names={() => undefined} />
              : <div className="flex h-full flex-col justify-center rounded-lg border border-border bg-surface p-3 text-center shadow-card">
                <p className="text-[13px] font-semibold">{widget.label}</p>
                <p className="mt-1 text-[11px] text-muted-foreground">{humanize(String(widget.kind ?? current.group))} · preview after publication</p>
              </div>}
          </div>;
        })}
      </GridLayout>}
    </div>

    <ConfigDrawer widget={configured} group={current.group} onClose={() => setConfiguring(null)}
      onApply={(changes) => configured && apply(updateWidget(draft, current.key, code, configured.code, changes))} />
    <AddWidgetDialog open={adding} onOpenChange={setAdding} definition={draft} onAdd={(input) => {
      try { apply(addWidget(draft, code, input).definition); return null; } catch (error) { return (error as Error).message; }
    }} />
    <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)} title="Remove widget?"
      description="The widget is removed from your working copy. Nothing changes for users until you publish."
      footer={<><Button variant="outline" onClick={() => setRemoving(null)}>Cancel</Button>
        <Button variant="destructive" onClick={() => { if (removing) apply(removeWidget(draft, current.key, code, removing)); setRemoving(null); }}><Trash2 />Remove</Button></>} />
    <Dialog open={conflict !== null} onOpenChange={(open) => !open && setConflict(null)} title="This dashboard was changed by someone else"
      description={`Another revision${conflict && conflict > 0 ? ` (version ${conflict})` : ""} was saved after you started editing. Your changes were not saved.`}
      footer={<><Button variant="outline" onClick={() => setConflict(null)}>Keep my working copy</Button>
        <Button onClick={async () => { setConflict(null); setDraft(null); await revisions.refetch(); setFeedback({ tone: "warning", text: "Loaded the latest revision. Re-apply your changes if still needed." }); }}>
          Load latest (discard mine)</Button></>} />
  </div>;
}
