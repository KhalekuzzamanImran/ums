"use client";

import { Building2, KeyRound, Network, ScrollText, Settings, Users, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";

const AREAS: { title: string; description: string; icon: LucideIcon; href?: string; status: string }[] = [
  { title: "Organizations and locations", description: "Browse the readable organization hierarchy.", icon: Building2, href: "/monitoring/locations", status: "Read-only" },
  { title: "Assets and systems", description: "Equipment and utility systems are provisioned through platform onboarding manifests.", icon: Network, status: "Platform tooling" },
  { title: "Users and permissions", description: "Memberships and role grants are managed by platform administrators.", icon: Users, status: "No tenant API" },
  { title: "Protocols and integrations", description: "Collector assignments and protocol configuration are activated through onboarding.", icon: KeyRound, status: "Platform tooling" },
  { title: "System settings", description: "Release switches and licensing are installation settings.", icon: Settings, status: "Installation" },
  { title: "Audit logs", description: "Audit events are recorded for every administrative change.", icon: ScrollText, status: "No tenant API" },
];

export default function AdminPage() {
  return <div>
    <PageHeader title="Administration" description="Administrative areas and how each is managed in this service version. Mutations are only offered where an authorized API exists." />
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{AREAS.map((area) => {
      const body = <div className="flex h-full flex-col rounded-lg border border-border bg-surface p-4 shadow-card">
        <div className="flex items-center gap-3"><span className="flex size-9 items-center justify-center rounded-md bg-surface-muted text-muted-foreground"><area.icon className="size-4" /></span>
          <p className="text-sm font-semibold">{area.title}</p></div>
        <p className="mt-2 flex-1 text-xs text-muted-foreground">{area.description}</p>
        <Badge className="mt-3 self-start">{area.status}</Badge></div>;
      return area.href ? <Link key={area.title} href={area.href} className="hover:opacity-90">{body}</Link> : <div key={area.title}>{body}</div>;
    })}</div>
  </div>;
}
