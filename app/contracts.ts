import { z } from "zod";

export const credentials = z.object({ email: z.email(), password: z.string().min(1).max(512) });
export const tokens = z.object({ access: z.string().min(1), refresh: z.string().min(1) });
export const workspace = z.object({ tenant: z.uuid(), organization: z.uuid() });

export type NavItem = { code: string; label: string; route: string | null; children: NavItem[] };
const navItem: z.ZodType<NavItem> = z.lazy(() =>
  z.object({ code: z.string(), label: z.string(), route: z.string().nullable(), children: z.array(navItem) }),
);
export const navigation = z.object({ items: z.array(navItem) });
export const dashboardList = z.object({
  dashboards: z.array(z.object({ code: z.string(), label: z.string(),
    widgets: z.array(z.object({ code: z.string(), label: z.string(), kind: z.string() })) })),
});

export const telemetryResult = z.object({
  results: z.array(z.object({ observed_at: z.string(), value: z.union([z.number(), z.string()]),
    unit: z.string().nullable(), quality: z.string() })),
  truncated: z.boolean(),
});
