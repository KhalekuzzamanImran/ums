"use client";

import { BellRing, Building, Cpu, Factory, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/errors";
import { alertFeed, devicePage, locationPage, sitePage } from "@/lib/api/schemas";
import { cn } from "@/lib/utils";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

function Stat({ icon: Icon, label, value, hint, href, tone, pending }:
  { icon: LucideIcon; label: string; value: string | null; hint?: string; href?: string; tone?: "critical"; pending?: boolean }) {
  const body = <div className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3.5 py-3 shadow-card transition-colors hover:border-border-strong">
    <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-md", tone === "critical" ? "bg-critical-soft text-critical" : "bg-primary-soft text-primary")}>
      <Icon className="size-4" /></span>
    <div className="min-w-0">
      <p className="truncate text-xs text-muted-foreground">{label}</p>
      {pending ? <Skeleton className="mt-1 h-5 w-12" /> : <p className="tabular text-lg font-semibold leading-6">{value ?? "—"}</p>}
      {hint && <p className="truncate text-[11px] text-subtle-foreground">{hint}</p>}
    </div>
  </div>;
  return href ? <Link href={href} className="block rounded-lg">{body}</Link> : body;
}

/** Counts for the selected scope, each from its own authorized endpoint; unavailable counts show "—". */
export function SummaryStrip() {
  const { selection } = useWorkspace();
  const opts = { query: { page_size: 1 }, retry: false as const, staleTime: 120_000 };
  const sites = useScopedQuery(selection.site ? null : "sites/", sitePage, { ...opts, level: "organization" });
  const locations = useScopedQuery("locations/", locationPage, { ...opts, query: { page_size: 1, ...(selection.site ? { site__public_id: selection.site } : {}) } });
  const devices = useScopedQuery("devices/", devicePage, { ...opts, query: { page_size: 1, ...(selection.site ? { site__public_id: selection.site } : {}),
    ...(selection.location ? { location__public_id: selection.location } : {}) } });
  const alerts = useScopedQuery("alerts/feed/", alertFeed, { query: { active_only: "true" }, retry: false, staleTime: 60_000, refetchInterval: 120_000 });
  const count = (query: { data?: { count?: number; results: unknown[] } }) => query.data ? String(query.data.count ?? query.data.results.length) : null;
  return <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
    {selection.site
      ? <Stat icon={Factory} label="Selected scope" value={selection.location ? "Location" : "Site"} hint="Data narrowed to this scope" />
      : <Stat icon={Factory} label="Sites" value={count(sites)} pending={sites.isPending} hint={sites.isError ? "Not readable" : "Readable in organization"} />}
    <Stat icon={Building} label="Buildings & locations" value={count(locations)} pending={locations.isPending} hint={locations.isError ? "Not readable" : undefined} href="/monitoring/locations" />
    <Stat icon={Cpu} label="Devices & meters" value={count(devices)} pending={devices.isPending} hint={devices.isError ? "Not readable" : undefined} href="/monitoring/devices" />
    <Stat icon={BellRing} label="Active alerts" tone={alerts.data && alerts.data.total > 0 ? "critical" : undefined}
      value={alerts.data ? alerts.data.total.toLocaleString() : null} pending={alerts.isPending && !alerts.isError}
      hint={alerts.isError ? (alerts.error instanceof ApiError && alerts.error.notFound ? "Alerting not enabled" : "Not readable") : undefined} href={alerts.data ? "/operations/alerts" : undefined} />
  </div>;
}
