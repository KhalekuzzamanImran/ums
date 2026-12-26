"use client";

import { Building2, KeyRound, Network, ScrollText, Settings, Users, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { AuditPanel, MembersPanel, OrganizationPanel, RolesPanel } from "@/components/admin/admin-panels";
import { EntitlementsPanel } from "@/components/admin/entitlements-panel";
import { InvitationsPanel } from "@/components/admin/invitations-panel";
import { PageHeader } from "@/components/shell/page-header";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { organizationSettings, tenantEntitlements } from "@/lib/admin";
import { invitationPage } from "@/lib/invitations";
import { useScopedQuery } from "@/lib/workspace";

type Area = { title: string; description: string; icon: LucideIcon; href?: string; status: string };

/** Areas still managed outside the tenant administration API in this service version. */
const PLATFORM_AREAS: Area[] = [
  { title: "Organizations and locations", description: "Browse the readable organization hierarchy.", icon: Building2, href: "/monitoring/locations", status: "Read-only" },
  { title: "Assets and systems", description: "Equipment and utility systems are provisioned through platform onboarding manifests.", icon: Network, status: "Platform tooling" },
  { title: "Protocols and integrations", description: "Collector assignments and protocol configuration are activated through onboarding.", icon: KeyRound, status: "Platform tooling" },
  { title: "Installation settings", description: "Release switches and licensing are installation settings.", icon: Settings, status: "Installation" },
];
const LEGACY_AREAS: Area[] = [
  ...PLATFORM_AREAS,
  { title: "Users and permissions", description: "Memberships and role grants are managed by platform administrators.", icon: Users, status: "No tenant API" },
  { title: "Audit logs", description: "Audit events are recorded for every administrative change.", icon: ScrollText, status: "No tenant API" },
];

export default function AdminPage() {
  // The tenant administration API (UI-14) answers 404 while its release switch is off.
  const probe = useScopedQuery("admin/organization/", organizationSettings, { level: "organization", retry: false });
  const invitations = useScopedQuery(probe.data ? "admin/invitations/" : null, invitationPage,
    { level: "organization", retry: false, query: { page: 1 } });
  // Licensing visibility (v1.24.0-rc.3) has its own release switch; hidden while it answers 404 or 403.
  const entitlements = useScopedQuery(probe.data ? "admin/entitlements/" : null, tenantEntitlements,
    { level: "organization", retry: false });
  const unavailable = probe.error?.status === 404;
  return <div className="space-y-6">
    <PageHeader title="Administration" description="Organization members, roles, audit trail and settings. Every change is authorized and audited by the service." />
    {probe.isPending ? <Skeleton className="h-64" />
      : unavailable ? <AreaGrid areas={LEGACY_AREAS} />
      : <>
        <Tabs defaultValue="members">
          <TabsList aria-label="Administration areas" className="max-w-full justify-start overflow-x-auto">
            <TabsTrigger value="members">Members</TabsTrigger><TabsTrigger value="roles">Roles</TabsTrigger>
            {invitations.data && <TabsTrigger value="invitations">Invitations</TabsTrigger>}
            <TabsTrigger value="audit">Audit</TabsTrigger><TabsTrigger value="organization">Organization</TabsTrigger>
            {entitlements.data && <TabsTrigger value="licensing">Licensing</TabsTrigger>}
          </TabsList>
          <TabsContent value="members" className="mt-3"><MembersPanel /></TabsContent>
          {invitations.data && <TabsContent value="invitations" className="mt-3"><InvitationsPanel /></TabsContent>}
          <TabsContent value="roles" className="mt-3"><RolesPanel /></TabsContent>
          <TabsContent value="audit" className="mt-3"><AuditPanel /></TabsContent>
          <TabsContent value="organization" className="mt-3"><OrganizationPanel /></TabsContent>
          {entitlements.data && <TabsContent value="licensing" className="mt-3"><EntitlementsPanel /></TabsContent>}
        </Tabs>
        <section><h2 className="mb-2 text-sm font-semibold">Managed by the platform</h2><AreaGrid areas={PLATFORM_AREAS} /></section>
      </>}
  </div>;
}

function AreaGrid({ areas }: { areas: Area[] }) {
  return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{areas.map((area) => {
    const body = <div className="flex h-full flex-col rounded-lg border border-border bg-surface p-4 shadow-card">
      <div className="flex items-center gap-3"><span className="flex size-9 items-center justify-center rounded-md bg-surface-muted text-muted-foreground"><area.icon className="size-4" /></span>
        <p className="text-sm font-semibold">{area.title}</p></div>
      <p className="mt-2 flex-1 text-xs text-muted-foreground">{area.description}</p>
      <Badge className="mt-3 self-start">{area.status}</Badge></div>;
    return area.href ? <Link key={area.title} href={area.href} className="hover:opacity-90">{body}</Link> : <div key={area.title}>{body}</div>;
  })}</div>;
}
