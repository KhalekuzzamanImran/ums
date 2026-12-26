"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, ShieldCheck, UserMinus } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { DataTable, SearchInput, useDebounced, type Column } from "@/components/data/data-table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { FieldError, Input, Label, NativeSelect } from "@/components/ui/input";
import { Dialog } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { useHierarchy } from "@/components/workspace/use-hierarchy";
import {
  adminAuditPage, adminMembership, adminMembershipPage, adminRole, adminRoles, assignablePermissions, groupPermissions,
  membershipProblems, organizationSettings, roleProblems, scopeLabel, toInstant, type AdminAuditEvent, type AdminMembership, type AdminRole,
} from "@/lib/admin";
import { apiPatch, apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { formatDateTime, humanize } from "@/lib/format";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const ORG = { level: "organization" as const, retry: false as const };

/** Send an administrative change in organization context and refresh every admin listing. */
function useAdminChange<T>(send: (headers: Record<string, string>, body: T) => Promise<unknown>, onDone?: () => void) {
  const { scope } = useWorkspace();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T) => send(scopeHeaders(scope, "organization"), body),
    onSuccess: () => {
      void client.invalidateQueries({ predicate: (query) => query.queryKey.some((part) => typeof part === "string" && part.startsWith("admin/")) });
      onDone?.();
    },
  });
}

const failure = (error: unknown) => (error instanceof ApiError ? error.message : error ? "The change could not be saved." : null);

function Problem({ error }: { error: unknown }) {
  const text = failure(error);
  return text ? <p role="alert" className="text-xs text-critical">{text}</p> : null;
}

/* ---------------- members ---------------- */

export function MembersPanel() {
  const [text, setText] = useState("");
  const [page, setPage] = useState(1);
  const q = useDebounced(text.trim());
  const members = useScopedQuery("admin/memberships/", adminMembershipPage, { ...ORG, query: { ...(q ? { q } : {}), page: String(page) } });
  const roles = useScopedQuery("admin/roles/", adminRoles, ORG);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<AdminMembership | null>(null);
  const [revoking, setRevoking] = useState<AdminMembership | null>(null);
  const columns: Column<AdminMembership>[] = [
    { id: "member", header: "Member", cell: (row) => <div><p className="font-medium">{row.user.email}</p>
      {row.user.name && <p className="text-xs text-muted-foreground">{row.user.name}</p>}</div> },
    { id: "role", header: "Role", cell: (row) => row.role.name },
    { id: "scope", header: "Scope", cell: scopeLabel },
    { id: "validity", header: "Access", cell: (row) => <div className="space-y-0.5">
      <Badge tone={row.current ? "success" : "neutral"}>{row.current ? "Current" : "Not current"}</Badge>
      {row.valid_to && <p className="text-[11px] text-muted-foreground">Ends {formatDateTime(row.valid_to)}</p>}</div> },
    { id: "actions", header: "", hideable: false, align: "right", cell: (row) => <div className="flex justify-end gap-1">
      <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setEditing(row); }}>Edit</Button>
      {row.current && <Button size="sm" variant="ghost" className="text-critical" onClick={(e) => { e.stopPropagation(); setRevoking(row); }}>
        <UserMinus />Revoke</Button>}</div> },
  ];
  return <div className="space-y-3">
    <DataTable caption="Organization members" columns={columns} rows={members.data?.results} rowKey={(row) => row.id}
      pending={members.isPending} error={members.error} onRetry={() => void members.refetch()}
      page={page} hasNext={members.data?.has_next} onPage={setPage}
      toolbar={<><SearchInput value={text} onChange={(value) => { setText(value); setPage(1); }} label="Search members by email" placeholder="Search by email…" />
        <Button size="sm" onClick={() => setAdding(true)} disabled={!roles.data}><Plus />Add member</Button></>} />
    {adding && roles.data && <AddMemberDialog roles={roles.data.results} onClose={() => setAdding(false)} />}
    {editing && roles.data && <EditMemberDialog membership={editing} roles={roles.data.results} onClose={() => setEditing(null)} />}
    {revoking && <RevokeDialog membership={revoking} onClose={() => setRevoking(null)} />}
  </div>;
}

function useScopeOptions() {
  const { workspaces } = useHierarchy();
  return [
    { value: "organization:", label: "Whole organization" },
    ...(workspaces?.sites ?? []).filter((site) => site.granted).map((site) => ({ value: `site:${site.id}`, label: `Site · ${site.name}` })),
    ...(workspaces?.locations ?? []).map((location) => ({ value: `location:${location.id}`, label: `Location · ${location.name}` })),
  ];
}

function AddMemberDialog({ roles, onClose }: { roles: AdminRole[]; onClose: () => void }) {
  const options = useScopeOptions();
  const [values, setValues] = useState({ email: "", role: "", scope: "organization:", validTo: "" });
  const [problems, setProblems] = useState<Record<string, string>>({});
  const save = useAdminChange((headers, body: object) => apiPost("admin/memberships/", body, adminMembership, { headers }), onClose);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const found = membershipProblems(values);
    setProblems(found);
    if (Object.keys(found).length) return;
    const [level, id] = values.scope.split(":");
    save.mutate({ email: values.email.trim(), role: values.role, scope: level === "organization" ? { level } : { level, id },
      ...(values.validTo ? { valid_to: toInstant(values.validTo) } : {}) });
  };
  return <Dialog open onOpenChange={(open) => { if (!open) onClose(); }} title="Add member"
    description="The person must already belong to this tenant. You can only assign roles whose permissions you hold.">
    <form onSubmit={submit} noValidate className="space-y-3">
      <Field id="m-email" label="Email" error={problems.email}>
        <Input id="m-email" type="email" value={values.email} onChange={(e) => setValues({ ...values, email: e.target.value })} /></Field>
      <Field id="m-role" label="Role" error={problems.role}>
        <NativeSelect id="m-role" value={values.role} onChange={(e) => setValues({ ...values, role: e.target.value })}>
          <option value="">Choose a role…</option>
          {roles.filter((role) => role.active).map((role) => <option key={role.id} value={role.id}>{role.name}</option>)}</NativeSelect></Field>
      <Field id="m-scope" label="Scope">
        <NativeSelect id="m-scope" value={values.scope} onChange={(e) => setValues({ ...values, scope: e.target.value })}>
          {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</NativeSelect></Field>
      <Field id="m-end" label="Access ends (optional)" error={problems.validTo}>
        <Input id="m-end" type="datetime-local" value={values.validTo} onChange={(e) => setValues({ ...values, validTo: e.target.value })} /></Field>
      <Problem error={save.error} />
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
        <Button type="submit" disabled={save.isPending}>{save.isPending && <Loader2 className="animate-spin" />}Add member</Button></div>
    </form>
  </Dialog>;
}

function EditMemberDialog({ membership, roles, onClose }: { membership: AdminMembership; roles: AdminRole[]; onClose: () => void }) {
  const [role, setRole] = useState(membership.role.id);
  const [validTo, setValidTo] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const save = useAdminChange((headers, body: object) => apiPatch(`admin/memberships/${membership.id}/`, body, adminMembership, { headers }), onClose);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const found = membershipProblems({ email: membership.user.email, role, validTo });
    setProblem(found.validTo ?? null);
    if (found.validTo) return;
    save.mutate({ ...(role !== membership.role.id ? { role } : {}), ...(validTo ? { valid_to: toInstant(validTo) } : {}) });
  };
  return <Dialog open onOpenChange={(open) => { if (!open) onClose(); }} title={`Edit ${membership.user.email}`} description={scopeLabel(membership)}>
    <form onSubmit={submit} noValidate className="space-y-3">
      <Field id="e-role" label="Role"><NativeSelect id="e-role" value={role} onChange={(e) => setRole(e.target.value)}>
        {roles.filter((item) => item.active || item.id === membership.role.id).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</NativeSelect></Field>
      <Field id="e-end" label="Access ends (optional)" error={problem ?? undefined}>
        <Input id="e-end" type="datetime-local" value={validTo} onChange={(e) => setValidTo(e.target.value)} /></Field>
      <Problem error={save.error} />
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
        <Button type="submit" disabled={save.isPending}>{save.isPending && <Loader2 className="animate-spin" />}Save</Button></div>
    </form>
  </Dialog>;
}

function RevokeDialog({ membership, onClose }: { membership: AdminMembership; onClose: () => void }) {
  const revoke = useAdminChange((headers) => apiPost(`admin/memberships/${membership.id}/revoke/`, {}, adminMembership, { headers }), onClose);
  return <Dialog open onOpenChange={(open) => { if (!open) onClose(); }} title="Revoke access"
    description={`${membership.user.email} loses ${membership.role.name} (${scopeLabel(membership)}) immediately. The record is kept for audit.`}
    footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="destructive" disabled={revoke.isPending} onClick={() => revoke.mutate(undefined)}>
        {revoke.isPending && <Loader2 className="animate-spin" />}Revoke access</Button></>}>
    <Problem error={revoke.error} />
  </Dialog>;
}

/* ---------------- roles ---------------- */

export function RolesPanel() {
  const roles = useScopedQuery("admin/roles/", adminRoles, ORG);
  const [editing, setEditing] = useState<AdminRole | "new" | null>(null);
  const columns: Column<AdminRole>[] = [
    { id: "name", header: "Role", cell: (row) => <div><p className="font-medium">{row.name}</p><p className="font-mono text-[11px] text-muted-foreground">{row.code}</p></div> },
    { id: "permissions", header: "Permissions", cell: (row) => `${row.permissions.length}` },
    { id: "members", header: "Members", cell: (row) => `${row.members}` },
    { id: "state", header: "State", cell: (row) => <div className="flex gap-1">
      {row.system && <Badge tone="info">System</Badge>}<Badge tone={row.active ? "success" : "neutral"}>{row.active ? "Active" : "Inactive"}</Badge></div> },
    { id: "actions", header: "", hideable: false, align: "right", cell: (row) => row.system ? null
      : <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setEditing(row); }}>Edit</Button> },
  ];
  return <div className="space-y-3">
    <DataTable caption="Organization roles" columns={columns} rows={roles.data?.results} rowKey={(row) => row.id}
      pending={roles.isPending} error={roles.error} onRetry={() => void roles.refetch()}
      toolbar={<Button size="sm" onClick={() => setEditing("new")}><Plus />New role</Button>} />
    {editing && <RoleDialog role={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
  </div>;
}

function RoleDialog({ role, onClose }: { role: AdminRole | null; onClose: () => void }) {
  const catalog = useScopedQuery("admin/permissions/", assignablePermissions, ORG);
  const [values, setValues] = useState({ code: "", name: role?.name ?? "", description: role?.description ?? "", active: role?.active ?? true });
  const [chosen, setChosen] = useState<Set<string>>(new Set(role?.permissions ?? []));
  const [problems, setProblems] = useState<Record<string, string>>({});
  const save = useAdminChange((headers, body: object) => role
    ? apiPatch(`admin/roles/${role.id}/`, body, adminRole, { headers })
    : apiPost("admin/roles/", body, adminRole, { headers }), onClose);
  const toggle = (code: string) => setChosen((current) => { const next = new Set(current); if (next.has(code)) next.delete(code); else next.add(code); return next; });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const found = roleProblems(values, !role);
    setProblems(found);
    if (Object.keys(found).length) return;
    save.mutate({ ...(role ? {} : { code: values.code }), name: values.name.trim(), description: values.description,
      permissions: [...chosen].sort(), ...(role ? { active: values.active } : {}) });
  };
  // Permissions the role has but the caller may not assign stay visible and fixed.
  const offered = new Set(catalog.data?.results.map((row) => row.code));
  const fixed = [...chosen].filter((code) => catalog.data && !offered.has(code));
  return <Dialog open onOpenChange={(open) => { if (!open) onClose(); }} title={role ? `Edit ${role.name}` : "New role"}
    description="Only permissions you hold organization-wide can be assigned.">
    <form onSubmit={submit} noValidate className="space-y-3">
      {!role && <Field id="r-code" label="Code" error={problems.code}>
        <Input id="r-code" className="font-mono" value={values.code} onChange={(e) => setValues({ ...values, code: e.target.value })} /></Field>}
      <Field id="r-name" label="Name" error={problems.name}>
        <Input id="r-name" value={values.name} onChange={(e) => setValues({ ...values, name: e.target.value })} /></Field>
      <Field id="r-description" label="Description (optional)">
        <Input id="r-description" value={values.description} onChange={(e) => setValues({ ...values, description: e.target.value })} /></Field>
      <fieldset className="max-h-56 space-y-2 overflow-y-auto rounded-md border border-border p-2">
        <legend className="px-1 text-xs font-medium">Permissions</legend>
        {catalog.isPending ? <Skeleton className="h-20" /> : catalog.error ? <ErrorState compact error={catalog.error} subject="assignable permissions" />
          : groupPermissions(catalog.data.results).map(([app, rows]) => <div key={app}>
            <p className="text-[11px] font-semibold uppercase text-muted-foreground">{humanize(app)}</p>
            {rows.map((row) => <label key={row.code} className="flex items-center gap-2 py-0.5 text-xs">
              <input type="checkbox" checked={chosen.has(row.code)} onChange={() => toggle(row.code)} />{row.name}</label>)}
          </div>)}
        {fixed.length > 0 && <p className="text-[11px] text-warning">This role also carries {fixed.length} permission(s) you do not hold, so the service will refuse changes to it.</p>}
      </fieldset>
      {role && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={values.active}
        onChange={(e) => setValues({ ...values, active: e.target.checked })} />Active</label>}
      <Problem error={save.error} />
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
        <Button type="submit" disabled={save.isPending}>{save.isPending && <Loader2 className="animate-spin" />}{role ? "Save role" : "Create role"}</Button></div>
    </form>
  </Dialog>;
}

/* ---------------- audit ---------------- */

export function AuditPanel() {
  const [category, setCategory] = useState("");
  const [actor, setActor] = useState("");
  const [page, setPage] = useState(1);
  const filters = useDebounced({ category: category.trim().toUpperCase(), actor: actor.trim() });
  const query = { page: String(page), ...(filters.category ? { category: filters.category } : {}), ...(filters.actor.includes("@") ? { actor: filters.actor } : {}) };
  const events = useScopedQuery("admin/audit/", adminAuditPage, { ...ORG, query });
  const columns: Column<AdminAuditEvent>[] = [
    { id: "when", header: "When", cell: (row) => formatDateTime(row.occurred_at) },
    { id: "action", header: "Action", cell: (row) => <div><p className="font-medium">{humanize(row.action)}</p><p className="text-[11px] text-muted-foreground">{row.category}</p></div> },
    { id: "actor", header: "Actor", cell: (row) => row.actor || humanize(row.actor_type) },
    { id: "object", header: "Object", cell: (row) => <span className="text-xs">{row.object_type} {row.object_repr || row.object_id}</span> },
    { id: "outcome", header: "Outcome", cell: (row) => <Badge tone={row.outcome === "SUCCESS" ? "success" : "warning"}>{humanize(row.outcome)}</Badge> },
  ];
  return <DataTable caption="Audit trail" columns={columns} rows={events.data?.results} rowKey={(row) => row.id}
    pending={events.isPending} error={events.error} onRetry={() => void events.refetch()} page={page} hasNext={events.data?.has_next} onPage={setPage}
    toolbar={<><SearchInput value={category} onChange={(value) => { setCategory(value); setPage(1); }} label="Filter by category" placeholder="Category, e.g. ADMINISTRATION" />
      <SearchInput value={actor} onChange={(value) => { setActor(value); setPage(1); }} label="Filter by actor email" placeholder="Actor email…" /></>} />;
}

/* ---------------- organization settings ---------------- */

export function OrganizationPanel() {
  const settings = useScopedQuery("admin/organization/", organizationSettings, ORG);
  if (settings.isPending) return <Skeleton className="h-48" />;
  if (settings.error) return <ErrorState error={settings.error} subject="organization settings" onRetry={() => void settings.refetch()} />;
  return <OrganizationForm key={settings.dataUpdatedAt} initial={settings.data} />;
}

function OrganizationForm({ initial }: { initial: { code: string; name: string; description: string; timezone: string } }) {
  const [values, setValues] = useState({ name: initial.name, description: initial.description, timezone: initial.timezone });
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const save = useAdminChange((headers, body: object) => apiPatch("admin/organization/", body, organizationSettings, { headers }), () => setSaved(true));
  const zones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [initial.timezone];
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSaved(false);
    if (!values.name.trim()) { setProblem("Enter the organization name."); return; }
    setProblem(null);
    save.mutate({ name: values.name.trim(), description: values.description, timezone: values.timezone });
  };
  return <Card><CardHeader><CardTitle className="flex items-center gap-2"><ShieldCheck className="size-4" />Organization {initial.code}</CardTitle></CardHeader>
    <CardContent><form onSubmit={submit} noValidate className="grid gap-3 sm:grid-cols-2">
      <Field id="o-name" label="Name" error={problem ?? undefined}>
        <Input id="o-name" value={values.name} onChange={(e) => setValues({ ...values, name: e.target.value })} /></Field>
      <Field id="o-zone" label="Time zone"><NativeSelect id="o-zone" value={values.timezone} onChange={(e) => setValues({ ...values, timezone: e.target.value })}>
        {[...new Set([values.timezone, ...zones])].map((zone) => <option key={zone} value={zone}>{zone}</option>)}</NativeSelect></Field>
      <div className="sm:col-span-2"><Field id="o-description" label="Description">
        <Input id="o-description" value={values.description} onChange={(e) => setValues({ ...values, description: e.target.value })} /></Field></div>
      <div className="flex items-center gap-3 sm:col-span-2"><Button type="submit" disabled={save.isPending}>{save.isPending && <Loader2 className="animate-spin" />}Save settings</Button>
        {saved && <span role="status" className="text-xs text-success">Saved.</span>}<Problem error={save.error} /></div>
    </form></CardContent></Card>;
}

function Field({ id, label, error, children }: { id: string; label: string; error?: string; children: ReactNode }) {
  return <div className="space-y-1"><Label htmlFor={id}>{label}</Label>{children}<FieldError>{error}</FieldError></div>;
}
