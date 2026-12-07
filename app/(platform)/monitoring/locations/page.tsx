"use client";

import { Building, Building2, Factory, Layers, MapPin } from "lucide-react";
import type { ScopeNode } from "@/app/hierarchy";
import { PageHeader } from "@/components/shell/page-header";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useHierarchy } from "@/components/workspace/use-hierarchy";
import { useWorkspace } from "@/lib/workspace";

function count(nodes: ScopeNode[], kind: ScopeNode["kind"]): number {
  return nodes.reduce((total, node) => total + (node.kind === kind ? 1 : 0) + count(node.children, kind), 0);
}

function Node({ node, depth }: { node: ScopeNode; depth: number }) {
  const { selection, select } = useWorkspace();
  const Icon = node.kind === "unit" ? (node.detail === "GROUP" ? Building2 : Layers) : node.kind === "site" ? Factory : node.children.length ? Building : MapPin;
  return <li>
    <div className="flex items-center gap-2 border-t border-border py-2 pr-3" style={{ paddingLeft: 12 + depth * 20 }}>
      <Icon className="size-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 truncate text-sm">{node.label}</span>
      <span className="text-[10px] uppercase tracking-wide text-subtle-foreground">{node.detail.toLowerCase()}</span>
      {node.kind !== "unit" && <Button size="sm" variant="ghost" onClick={() => select({ ...selection, site: node.site, location: node.location })}>Open</Button>}
    </div>
    {node.children.length > 0 && <ul>{node.children.map((child) => <Node key={child.id} node={child} depth={depth + 1} />)}</ul>}
  </li>;
}

export default function LocationsPage() {
  const { tree, hierarchyError } = useHierarchy();
  return <div>
    <PageHeader title="Location Explorer" description="The organization hierarchy you can read: groups, concerns, sites, buildings, floors and nested locations." />
    {tree === null ? (hierarchyError ? <ErrorState error={hierarchyError} subject="the location hierarchy" /> : <Skeleton className="h-64" />)
      : !tree.length ? <EmptyState icon={MapPin} title="No readable locations" />
      : <><div className="mb-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
          <span>{count(tree, "unit")} groups and concerns</span>·<span>{count(tree, "site")} sites</span>·<span>{count(tree, "location")} locations</span></div>
        <ul className="overflow-hidden rounded-lg border border-border bg-surface shadow-card [&>li:first-child>div]:border-t-0">{tree.map((node) => <Node key={node.id} node={node} depth={0} />)}</ul></>}
  </div>;
}
