import { z } from "zod";
import type { ScopeNode } from "@/app/hierarchy";

export const invitationRoles = z.object({ results: z.array(z.object({ id: z.uuid(), name: z.string(), code: z.string() })) });
const states = z.enum(["PENDING", "ACCEPTED", "EXPIRED", "REVOKED", "SUPERSEDED"]);
const accountType = z.enum(["new", "existing"]);
export const invitation = z.object({
  id: z.uuid(), email: z.email(), role: invitationRoles.shape.results.element,
  scope: z.object({ level: z.enum(["organization", "unit", "site", "location"]), name: z.string().nullable() }),
  status: states, account: accountType, expires_at: z.string(),
});
export type Invitation = z.infer<typeof invitation>;
export const invitationPage = z.object({ results: z.array(invitation), has_next: z.boolean() });
export const issuedInvitation = invitation.extend({
  activation_link: z.url({ protocol: /^https$/ }).optional(),
});
export const acceptedInvitation = z.object({ email: z.email(), organization: z.string() });
export const invitationPreview = acceptedInvitation.extend({ account: accountType, expires_at: z.string() });
export type InvitationPreview = z.infer<typeof invitationPreview>;

export function invitationScopeOptions(nodes: ScopeNode[]): { value: string; label: string }[] {
  return nodes.flatMap((node) => [
    { value: `${node.kind}:${node.id}`, label: `${node.label} (${node.kind})` },
    ...invitationScopeOptions(node.children),
  ]);
}
