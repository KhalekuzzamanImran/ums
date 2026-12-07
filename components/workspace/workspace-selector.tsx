"use client";

import {
  Building, Building2, Check, ChevronDown, ChevronRight, ChevronsUpDown, Factory, Layers, MapPin, Search,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import type { ScopeNode } from "@/app/hierarchy";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/errors";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { Tooltip } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useWorkspace, type Selection } from "@/lib/workspace";
import { pathTo, useHierarchy } from "./use-hierarchy";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function NodeIcon({ node }: { node: ScopeNode }) {
  const className = "size-3.5 shrink-0";
  if (node.kind === "unit") return node.detail === "GROUP" ? <Building2 className={className} /> : <Layers className={className} />;
  if (node.kind === "site") return <Factory className={className} />;
  return /floor|zone|room|area/i.test(node.detail) ? <MapPin className={className} /> : <Building className={className} />;
}

/** Applies the default workspace for the user's actual readable scope and drops stale selections. */
export function useDefaultWorkspace() {
  const { selection, select } = useWorkspace();
  const { tenants, discoveryUnavailable, organizations, units, sites } = useHierarchy();

  useEffect(() => {
    if (!tenants.data) return;
    const list = tenants.data.tenants;
    if (selection.tenant && !list.some((t) => t.public_id === selection.tenant)) select({});
    else if (!selection.tenant && list.length === 1) select({ tenant: list[0].public_id });
  }, [tenants.data, selection.tenant, select]);

  useEffect(() => {
    if (!selection.tenant || !organizations.data) return;
    const list = organizations.data.results;
    if (selection.organization && !list.some((o) => o.public_id === selection.organization)) select({ tenant: selection.tenant });
    else if (!selection.organization && list.length === 1) select({ tenant: selection.tenant, organization: list[0].public_id });
  }, [organizations.data, selection.tenant, selection.organization, select]);

  // A user who can read exactly one site and no organization units is site-scoped: open that site.
  // Units the role may not read (403) count as none: site operators rarely hold unit grants.
  const unitsForbidden = units.error instanceof ApiError && units.error.forbidden;
  useEffect(() => {
    if (!selection.organization || selection.site || !sites.data) return;
    const noUnits = unitsForbidden || units.data?.results.length === 0;
    if (noUnits && sites.data.results.length === 1) {
      select({ ...selection, site: sites.data.results[0].public_id });
    }
  }, [units.data, unitsForbidden, sites.data, selection, select]);

  return { discoveryUnavailable };
}

export function useWorkspaceLabels() {
  const { selection } = useWorkspace();
  const { tenants, organizations, tree } = useHierarchy();
  const tenant = tenants.data?.tenants.find((t) => t.public_id === selection.tenant);
  const organization = organizations.data?.results.find((o) => o.public_id === selection.organization);
  const path = useMemo(() => tree && selection.site ? pathTo(tree, (node) => selection.location
    ? node.kind === "location" && node.location === selection.location
    : node.kind === "site" && node.site === selection.site) : [], [tree, selection.site, selection.location]);
  const leaf = path.at(-1);
  return {
    tenant: tenant?.name ?? (selection.tenant ? "Tenant" : undefined),
    organization: organization?.name,
    path,
    title: leaf?.label ?? organization?.name ?? tenant?.name ?? "All authorized organizations",
    level: leaf ? (leaf.kind === "site" ? "site" : "location") : selection.organization ? "organization" : "portfolio",
    leaf,
  } as const;
}

function ManualTenant({ onSubmit }: { onSubmit: (tenant: string) => void }) {
  const [value, setValue] = useState("");
  const invalid = value !== "" && !UUID.test(value.trim());
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (UUID.test(value.trim())) onSubmit(value.trim().toLowerCase());
  };
  return <form onSubmit={submit} className="space-y-2 p-3">
    <p className="text-xs text-muted-foreground">
      Tenant discovery is not enabled on this server. Enter the tenant identifier provided by your administrator.
    </p>
    <Input aria-label="Tenant identifier" placeholder="00000000-0000-0000-0000-000000000000" value={value}
      aria-invalid={invalid} onChange={(event) => setValue(event.target.value)} className="font-mono text-xs" />
    <Button size="sm" className="w-full" disabled={!UUID.test(value.trim())}>Open tenant</Button>
  </form>;
}

function TreeNode({ node, depth, selection, onSelect, expanded, toggle }: {
  node: ScopeNode; depth: number; selection: Selection; onSelect: (node: ScopeNode) => void;
  expanded: Set<string>; toggle: (id: string) => void;
}) {
  const selectable = node.kind !== "unit";
  const active = node.kind === "location" ? selection.location === node.location
    : node.kind === "site" ? selection.site === node.site && !selection.location : false;
  const open = expanded.has(node.id);
  return <li role="treeitem" aria-expanded={node.children.length ? open : undefined} aria-selected={active}>
    <div className={cn("group flex items-center gap-1 rounded-md pr-2 text-sm", active ? "bg-primary-soft text-primary" : "hover:bg-surface-muted")}
      style={{ paddingLeft: depth * 14 + 4 }}>
      <button type="button" aria-label={open ? `Collapse ${node.label}` : `Expand ${node.label}`} onClick={() => toggle(node.id)}
        className={cn("rounded p-0.5 text-muted-foreground", !node.children.length && "invisible")}>
        {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
      </button>
      <button type="button" disabled={!selectable} onClick={() => onSelect(node)}
        className={cn("flex min-w-0 flex-1 items-center gap-2 py-1.5 text-left", !selectable && "cursor-default text-muted-foreground")}>
        <NodeIcon node={node} />
        <span className="truncate">{node.label}</span>
        <span className="ml-auto shrink-0 text-[10px] uppercase tracking-wide text-subtle-foreground">{node.detail.toLowerCase()}</span>
        {active && <Check className="size-3.5 shrink-0" />}
      </button>
    </div>
    {open && node.children.length > 0 && <ul role="group">{node.children.map((child) =>
      <TreeNode key={child.id} node={child} depth={depth + 1} selection={selection} onSelect={onSelect} expanded={expanded} toggle={toggle} />)}</ul>}
  </li>;
}

function filterTree(nodes: ScopeNode[], term: string): ScopeNode[] {
  if (!term) return nodes;
  return nodes.flatMap((node) => {
    const children = filterTree(node.children, term);
    return node.label.toLowerCase().includes(term) || children.length ? [{ ...node, children }] : [];
  });
}

function allIds(nodes: ScopeNode[]): string[] {
  return nodes.flatMap((node) => [node.id, ...allIds(node.children)]);
}

export function WorkspaceSelector({ compact }: { compact?: boolean }) {
  const { selection, select } = useWorkspace();
  const { tenants, discoveryUnavailable, organizations, tree, units } = useHierarchy();
  const labels = useWorkspaceLabels();
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const filtered = useMemo(() => filterTree(tree ?? [], term.trim().toLowerCase()), [tree, term]);
  const shownExpanded = term ? new Set(allIds(filtered)) : expanded;
  const toggle = (id: string) => setExpanded((current) => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  // Opening the panel expands the path to the current selection.
  const onOpenChange = (next: boolean) => {
    if (next) setExpanded((current) => new Set([...current, ...labels.path.map((node) => node.id)]));
    setOpen(next);
  };

  const choose = (node: ScopeNode) => {
    select({ tenant: selection.tenant, organization: selection.organization, site: node.site, location: node.location });
    setOpen(false);
  };
  const subtitle = [labels.tenant, labels.path.length ? labels.organization : undefined].filter(Boolean).join(" · ");

  const trigger = <PopoverTrigger asChild>
    <button type="button" aria-label="Select workspace" className={cn(
      "flex w-full items-center gap-2.5 rounded-lg border border-nav-border bg-nav-surface text-left text-nav-foreground transition-colors hover:border-slate-600",
      compact ? "size-10 justify-center p-0" : "px-2.5 py-2")}>
      <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-primary/20 text-blue-300">
        {labels.level === "site" ? <Factory className="size-4" /> : labels.level === "location" ? <MapPin className="size-4" /> : <Building2 className="size-4" />}
      </span>
      {!compact && <>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold leading-4">{labels.title}</span>
          <span className="block truncate text-[11px] leading-4 text-nav-muted">{subtitle || "Select a workspace"}</span>
        </span>
        <ChevronsUpDown className="size-4 shrink-0 text-nav-muted" />
      </>}
    </button>
  </PopoverTrigger>;

  return <Popover open={open} onOpenChange={onOpenChange}>
    {compact ? <Tooltip content={labels.title}>{trigger}</Tooltip> : trigger}
    <PopoverContent side={compact ? "right" : "bottom"} className="w-[min(22rem,calc(100vw-1.5rem))] p-0">
      <div className="border-b border-border px-3 py-2.5">
        <p className="text-xs font-semibold text-foreground">Workspace</p>
        <p className="text-[11px] text-muted-foreground">Only scopes you are authorized to access are listed.</p>
      </div>
      <div className="max-h-[min(32rem,70vh)] overflow-y-auto scrollbar-thin">
        <section aria-label="Tenants" className="border-b border-border p-2">
          <p className="px-1 pb-1 text-[10px] font-semibold uppercase tracking-wider text-subtle-foreground">Tenant</p>
          {discoveryUnavailable ? <ManualTenant onSubmit={(tenant) => select({ tenant })} />
            : tenants.isPending ? <Skeleton className="h-8" />
            : tenants.error ? <ErrorState compact error={tenants.error} onRetry={() => tenants.refetch()} subject="your tenants" />
            : tenants.data.tenants.length === 0 ? <p className="px-1 py-2 text-xs text-muted-foreground">Your account has no active tenant membership.</p>
            : <ul>{tenants.data.tenants.map((tenant) => <li key={tenant.public_id}>
              <button type="button" onClick={() => select({ tenant: tenant.public_id })} className={cn(
                "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-muted",
                tenant.public_id === selection.tenant && "font-semibold text-primary")}>
                <Building2 className="size-3.5" /><span className="truncate">{tenant.name}</span>
                {tenant.public_id === selection.tenant && <Check className="ml-auto size-3.5" />}
              </button></li>)}</ul>}
        </section>
        {selection.tenant && <section aria-label="Organizations" className="border-b border-border p-2">
          <p className="px-1 pb-1 text-[10px] font-semibold uppercase tracking-wider text-subtle-foreground">Organization</p>
          {organizations.isPending ? <Skeleton className="h-8" />
            : organizations.error ? <ErrorState compact error={organizations.error} subject="this tenant" />
            : organizations.data.results.length === 0 ? <p className="px-1 py-2 text-xs text-muted-foreground">No organizations are accessible in this tenant.</p>
            : <ul>{organizations.data.results.map((org) => <li key={org.public_id}>
              <button type="button" onClick={() => select({ tenant: selection.tenant, organization: org.public_id })} className={cn(
                "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-muted",
                org.public_id === selection.organization && !selection.site && "bg-primary-soft font-semibold text-primary",
                org.public_id === selection.organization && selection.site && "font-semibold")}>
                <Building className="size-3.5" /><span className="truncate">{org.name}</span>
                {org.public_id === selection.organization && <span className="ml-auto text-[10px] text-subtle-foreground">
                  {selection.site ? "narrowed" : <Check className="size-3.5 text-primary" />}</span>}
              </button></li>)}</ul>}
        </section>}
        {selection.organization && <section aria-label="Sites and locations" className="p-2">
          <div className="flex items-center gap-2 px-1 pb-1.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-subtle-foreground">Sites and locations</p>
          </div>
          <div className="relative mb-1.5">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-subtle-foreground" />
            <Input aria-label="Filter sites and locations" value={term} onChange={(e) => setTerm(e.target.value)}
              placeholder="Filter…" className="h-8 pl-8 text-xs" />
          </div>
          {tree === null ? (units.error ? <ErrorState compact error={units.error} subject="the location hierarchy" /> : <Skeleton className="h-24" />)
            : filtered.length === 0 ? <p className="px-1 py-2 text-xs text-muted-foreground">{term ? "No matching scope." : "No sites are readable in this organization."}</p>
            : <ul role="tree" aria-label="Location hierarchy">{filtered.map((node) =>
              <TreeNode key={node.id} node={node} depth={0} selection={selection} onSelect={choose} expanded={shownExpanded} toggle={toggle} />)}</ul>}
        </section>}
      </div>
    </PopoverContent>
  </Popover>;
}
