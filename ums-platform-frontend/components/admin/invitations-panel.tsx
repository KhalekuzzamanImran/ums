"use client";

import { useState, type FormEvent } from "react";
import { DataTable, type Column } from "@/components/data/data-table";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { Dialog } from "@/components/ui/sheet";
import { useHierarchy } from "@/components/workspace/use-hierarchy";
import { apiPost, scopeHeaders } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { formatDateTime, humanize } from "@/lib/format";
import {
  invitation, invitationPage, invitationRoles, invitationScopeOptions, issuedInvitation, type Invitation,
} from "@/lib/invitations";
import { useScopedQuery, useWorkspace } from "@/lib/workspace";

const ORG = { level: "organization" as const, retry: false as const };

export function InvitationsPanel() {
  const { scope } = useWorkspace();
  return <InvitationList key={JSON.stringify([scope.tenant, scope.organization])} />;
}

function InvitationList() {
  const { scope } = useWorkspace();
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [confirmation, setConfirmation] = useState<{ row: Invitation; action: "resend" | "revoke" }>();
  const [link, setLink] = useState<string>();
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const list = useScopedQuery("admin/invitations/", invitationPage, {
    ...ORG, query: { page }, refetchOnMount: "always",
  });
  const roles = useScopedQuery(list.data ? "admin/invitations/roles/" : null, invitationRoles, ORG);

  async function save(path: string, body: unknown, action: "created" | "resent" | "revoked") {
    setPending(true);
    setError("");
    setNotice("");
    try {
      const headers = scopeHeaders(scope, "organization");
      if (action === "revoked") {
        await apiPost(path, body, invitation, { headers });
      } else {
        const issued = await apiPost(path, body, issuedInvitation, { headers });
        setLink(issued.activation_link);
      }
      setNotice(`Invitation ${action}.`);
      setCreating(false);
      setConfirmation(undefined);
      if (page === 1) await list.refetch();
      else setPage(1);
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "The invitation could not be saved.");
    } finally {
      setPending(false);
    }
  }

  const columns: Column<Invitation>[] = [
    { id: "email", header: "Email", cell: (row) => row.email },
    { id: "role", header: "Role", cell: (row) => row.role.name },
    { id: "scope", header: "Scope", cell: (row) => row.scope.name ?? "Whole organization" },
    { id: "status", header: "Status", cell: (row) => humanize(row.status) },
    { id: "expires", header: "Expires", cell: (row) => formatDateTime(row.expires_at) },
    { id: "actions", header: "", cell: (row) => row.status === "PENDING" || row.status === "EXPIRED" ? (
      <div className="flex gap-1">
        <Button variant="ghost" size="sm" onClick={() => { setError(""); setConfirmation({ row, action: "resend" }); }}>Resend</Button>
        <Button variant="ghost" size="sm" onClick={() => { setError(""); setConfirmation({ row, action: "revoke" }); }}>Revoke</Button>
      </div>
    ) : null },
  ];

  return <section className="space-y-3">
    <p role="status" className="text-sm">{notice}</p>
    <DataTable caption="User invitations" columns={columns} rows={list.data?.results}
      rowKey={(row) => row.id} pending={list.isPending} error={list.error} onRetry={() => void list.refetch()}
      page={page} hasNext={list.data?.has_next} onPage={setPage}
      toolbar={<>
        <Button size="sm" variant="outline" disabled={list.isFetching} onClick={() => void list.refetch()}>Refresh invitations</Button>
        <Button size="sm" disabled={!roles.data?.results.length} onClick={() => { setError(""); setCreating(true); }}>Invite user</Button>
      </>} />
    {creating && roles.data && <InviteForm roles={roles.data.results} pending={pending} error={error}
      close={() => setCreating(false)} submit={(body) => void save("admin/invitations/", body, "created")} />}
    {confirmation && <Dialog open onOpenChange={(open) => { if (!open && !pending) setConfirmation(undefined); }}
      title={confirmation.action === "resend" ? "Resend invitation" : "Revoke invitation"}
      description={`This invalidates the current link for ${confirmation.row.email}.`}>
      {error && <p role="alert" className="text-sm text-critical">{error}</p>}
      <Button disabled={pending} onClick={() => void save(
        `admin/invitations/${confirmation.row.id}/${confirmation.action}/`, {},
        confirmation.action === "resend" ? "resent" : "revoked",
      )}>{confirmation.action === "resend" ? "Resend invitation" : "Revoke invitation"}</Button>
    </Dialog>}
    {link && <Dialog open onOpenChange={(open) => { if (!open) setLink(undefined); }} title="Secure manual delivery"
      description="Share this one-time link with the recipient over your approved secure channel. Copy it before closing.">
      <Label htmlFor="invitation-link">Activation link</Label>
      <Input id="invitation-link" readOnly value={link} onFocus={(event) => event.target.select()} />
      <Button variant="outline" onClick={() => setLink(undefined)}>Done</Button>
    </Dialog>}
  </section>;
}

function InviteForm({ roles, pending, error, close, submit }: {
  roles: { id: string; name: string }[];
  pending: boolean;
  error: string;
  close: () => void;
  submit: (body: { email: string; role: string; scope: { level: string; id?: string } }) => void;
}) {
  const { tree } = useHierarchy();
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const [level, id] = String(data.get("scope")).split(":");
    submit({ email: String(data.get("email")).trim(), role: String(data.get("role")), scope: { level, ...(id && { id }) } });
  }

  return <Dialog open onOpenChange={(open) => { if (!open && !pending) close(); }} title="Invite user"
    description="Choose the access this person will receive when they accept the invitation.">
    <form className="space-y-3" onSubmit={create}>
      <div><Label htmlFor="invite-email">Email</Label><Input id="invite-email" name="email" type="email" maxLength={254} required /></div>
      <div><Label htmlFor="invite-role">Role</Label><NativeSelect id="invite-role" name="role" defaultValue="" required>
        <option value="" disabled>Choose a role</option>
        {roles.map((role) => <option key={role.id} value={role.id}>{role.name}</option>)}
      </NativeSelect></div>
      <div><Label htmlFor="invite-scope">Hierarchy scope</Label><NativeSelect id="invite-scope" name="scope">
        <option value="organization:">Whole organization</option>
        {invitationScopeOptions(tree ?? []).map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </NativeSelect></div>
      {error && <p role="alert" className="text-sm text-critical">{error}</p>}
      <Button type="submit" disabled={pending}>{pending ? "Sending…" : "Create invitation"}</Button>
    </form>
  </Dialog>;
}
