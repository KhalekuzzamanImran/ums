import { z } from "zod";

/* Tenant organization administration (backend v1.21.0-rc.1, UI-14). The service enforces
 * organization-wide grants, no-escalation and no-self-change rules; the client only
 * presents what it is given and validates input shape before sending. */

export const assignablePermissions = z.object({ results: z.array(z.object({ code: z.string(), name: z.string() })) });
export type AssignablePermission = z.infer<typeof assignablePermissions>["results"][number];

export const adminRole = z.object({
  id: z.uuid(), code: z.string(), name: z.string(), description: z.string(), system: z.boolean(),
  active: z.boolean(), permissions: z.array(z.string()), members: z.number().int(),
});
export type AdminRole = z.infer<typeof adminRole>;
export const adminRoles = z.object({ results: z.array(adminRole) });

const scope = z.object({
  level: z.enum(["organization", "unit", "site", "location"]), id: z.uuid().nullable().optional(), name: z.string().nullable().optional(),
});
export const adminMembership = z.object({
  id: z.uuid(),
  user: z.object({ id: z.uuid(), email: z.string(), name: z.string(), active: z.boolean() }),
  role: z.object({ id: z.uuid(), code: z.string(), name: z.string() }),
  scope, valid_from: z.string().nullable(), valid_to: z.string().nullable(), current: z.boolean(),
});
export type AdminMembership = z.infer<typeof adminMembership>;
export const adminMembershipPage = z.object({ results: z.array(adminMembership), page: z.number().int(), has_next: z.boolean() });

export const adminAuditPage = z.object({
  results: z.array(z.object({
    id: z.uuid(), occurred_at: z.string(), category: z.string(), action: z.string(), outcome: z.string(),
    actor_type: z.string(), actor: z.string(), object_type: z.string(), object_id: z.string(), object_repr: z.string(),
    message: z.string(), request_id: z.string().nullable(),
  })),
  page: z.number().int(), has_next: z.boolean(),
});
export type AdminAuditEvent = z.infer<typeof adminAuditPage>["results"][number];

export const organizationSettings = z.object({
  id: z.uuid(), code: z.string(), name: z.string(), description: z.string(), timezone: z.string(),
});

/** Group permission codes by application for the role editor. */
export function groupPermissions(rows: AssignablePermission[]) {
  const groups = new Map<string, AssignablePermission[]>();
  for (const row of rows) {
    const app = row.code.split(".")[0];
    groups.set(app, [...(groups.get(app) ?? []), row]);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}

const ROLE_CODE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/;

export function roleProblems(values: { code?: string; name: string }, creating: boolean) {
  const problems: Record<string, string> = {};
  if (creating && !ROLE_CODE.test(values.code ?? "")) problems.code = "Use 1–80 letters, digits, '_' or '-'.";
  if (!values.name.trim() || values.name.length > 150) problems.name = "Enter a name of at most 150 characters.";
  return problems;
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** Validate the add-member form; an end date must be in the future and after any start. */
export function membershipProblems(values: { email: string; role: string; validTo: string }, now = Date.now()) {
  const problems: Record<string, string> = {};
  if (!EMAIL.test(values.email.trim())) problems.email = "Enter the member's email address.";
  if (!values.role) problems.role = "Choose a role.";
  if (values.validTo) {
    const end = Date.parse(values.validTo);
    if (Number.isNaN(end) || end <= now) problems.validTo = "The end must be in the future.";
  }
  return problems;
}

/** A local datetime-input value as an ISO-8601 instant with offset (the service rejects naive times). */
export function toInstant(local: string) {
  return local ? new Date(local).toISOString() : null;
}

export function scopeLabel(membership: AdminMembership) {
  return membership.scope.level === "organization" ? "Whole organization" : `${membership.scope.name} (${membership.scope.level})`;
}
