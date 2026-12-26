import { z } from "zod";

/*
 * Response contracts for Common UMS OpenAPI v1.17.0-rc.1 (additive to the frozen
 * v1 contract). Decimal quantities are strings or null; null means unavailable.
 */
const decimal = z.string().nullable();
const page = <T extends z.ZodType>(item: T) =>
  z.object({ count: z.number().optional(), next: z.string().nullable().optional(), results: z.array(item) });
const bounded = <T extends z.ZodType>(item: T) => z.object({ results: z.array(item), truncated: z.boolean() });
/** Organization-wide feeds (UI-07): bounded rows plus the exact authorized total. */
const feed = <T extends z.ZodType>(item: T) => z.object({ results: z.array(item), truncated: z.boolean(), total: z.number().int().nonnegative() });
/** Optional arrays the backend may send as null (absent for this widget kind). */
const list = <T extends z.ZodType>(item: T) => z.array(item).nullish().transform((value) => value ?? []);

export const identity = z.object({
  public_id: z.uuid(), email: z.string(), first_name: z.string(), last_name: z.string(), is_active: z.boolean(),
});
export type Identity = z.infer<typeof identity>;

export const accessibleTenants = z.object({
  tenants: z.array(z.object({ public_id: z.uuid(), code: z.string(), name: z.string() })),
  truncated: z.boolean(),
});
export type Tenant = z.infer<typeof accessibleTenants>["tenants"][number];

// Accessible workspace discovery (backend v1.19.0-rc.1, UI-08): minimal, grant-derived tree.
const workspaceNode = z.object({
  id: z.uuid(), code: z.string(), name: z.string(), parent: z.uuid().nullable(), granted: z.boolean(),
});
export const accessibleWorkspaces = z.object({
  organizations: z.array(z.object({
    id: z.uuid(), code: z.string(), name: z.string(), access: z.enum(["ORGANIZATION", "RESTRICTED"]),
    units: z.array(workspaceNode), sites: z.array(workspaceNode),
    locations: z.array(workspaceNode.extend({ site: z.uuid().nullable() })),
    truncated: z.boolean(),
  })),
  truncated: z.boolean(),
});
export type AccessibleWorkspace = z.infer<typeof accessibleWorkspaces>["organizations"][number];

// Measurement discovery (UI-09): readable bindings with the widget kinds the caller may render.
export const metricBindingPage = z.object({
  results: z.array(z.object({
    device: z.object({ id: z.uuid(), code: z.string(), name: z.string(), site: z.uuid(), location: z.uuid().nullable() }),
    metric: z.object({
      id: z.uuid(), code: z.string(), name: z.string(), value_type: z.string(), unit: z.string().nullable(),
    }),
    widget_kinds: z.array(z.string()),
  })),
  page: z.number().int(),
  has_next: z.boolean(),
});
export type MetricBinding = z.infer<typeof metricBindingPage>["results"][number];

// Report discovery (UI-10).
export const reportDefinitions = z.object({
  results: z.array(z.object({
    id: z.uuid(), code: z.string(), name: z.string(), description: z.string(), data_source: z.string(),
    allowed_formats: z.array(z.string()), default_format: z.string(), requires_period: z.boolean(),
    parameters: z.array(z.object({
      key: z.string(), label: z.string(), data_type: z.string(), required: z.boolean(),
      default: z.unknown().optional(), validation: z.record(z.string(), z.unknown()),
    })),
  })),
});
export type ReportDefinition = z.infer<typeof reportDefinitions>["results"][number];
export const myReportRuns = z.object({
  results: z.array(z.object({
    id: z.uuid(), definition: z.object({ id: z.uuid(), name: z.string() }), run_state: z.string(),
    output_format: z.string(), requested_at: z.string(), finished_at: z.string().nullable(),
    row_count: z.number().nullable(), error_code: z.string(), artifact_id: z.uuid().nullable(),
  })),
});

// Global search (UI-11).
export const searchResult = z.object({
  results: z.array(z.object({
    type: z.enum(["location", "device", "equipment", "controller"]), id: z.uuid(), code: z.string(),
    name: z.string(), site: z.uuid().nullable(), location: z.uuid().nullable(),
  })),
  truncated: z.array(z.string()),
});
export type SearchHit = z.infer<typeof searchResult>["results"][number];

// Utility-to-dashboard mapping (UI-12): published template instances that declare the utility.
export const utilityDashboardMap = z.object({
  results: z.array(z.object({
    utility: z.object({ id: z.uuid(), code: z.string(), name: z.string(), description: z.string() }),
    dashboards: z.array(z.object({ code: z.string(), label: z.string(), template: z.string() })),
  })),
});

export const organizationPage = page(z.object({
  public_id: z.uuid(), code: z.string(), name: z.string(), timezone: z.string().optional(),
}));
export type Organization = z.infer<typeof organizationPage>["results"][number];

export const unitPage = page(z.object({
  public_id: z.uuid(), parent: z.uuid().nullable(), type: z.string(), code: z.string(), name: z.string(),
}));
export const sitePage = page(z.object({
  public_id: z.uuid(), concern: z.uuid(), code: z.string(), name: z.string(),
  timezone: z.string().optional(), address: z.string().optional(),
}));
export const locationPage = page(z.object({
  // DRF omits the dotted parent field for top-level locations, so absent means null.
  public_id: z.uuid(), site: z.uuid(), parent_location: z.uuid().nullish().transform((value) => value ?? null),
  code: z.string(), name: z.string(), location_type: z.string().optional().default(""),
}));

export type NavItem = { code: string; label: string; icon: string; route: string | null; children: NavItem[] };
const navItem: z.ZodType<NavItem> = z.lazy(() => z.object({
  code: z.string(), label: z.string(), icon: z.string().default("dashboard"),
  route: z.string().nullable(), children: z.array(navItem),
}));
export const navigation = z.object({ items: z.array(navItem) });

export const widgetDisplay = z.object({
  refresh_seconds: z.number().int().min(5).max(86_400).optional(),
  time_range_hours: z.number().int().min(1).max(744).optional(),
  decimals: z.number().int().min(0).max(6).optional(),
  format: z.enum(["number", "percent", "duration", "state"]).optional(),
  thresholds: z.array(z.object({ value: z.number(), level: z.enum(["warning", "critical"]) })).max(5).optional(),
});
export type WidgetDisplay = z.infer<typeof widgetDisplay>;

const layout = { x: z.number().int(), y: z.number().int(), width: z.number().int(), height: z.number().int() };
const widgetBase = { code: z.string(), label: z.string(), display: widgetDisplay.optional(), ...layout };

export const dashboardGroups = {
  dashboards: z.object({ dashboards: z.array(z.object({ code: z.string(), label: z.string(), widgets: z.array(z.object({
    ...widgetBase, kind: z.string(), device: z.uuid(), metric: z.uuid() })) })) }),
  "analytics-dashboards": z.object({ dashboards: z.array(z.object({ code: z.string(), label: z.string(), widgets: z.array(z.object({
    ...widgetBase, kind: z.string(), revision: z.string(), unit: z.string() })) })) }),
  "equipment-analytics-dashboards": z.object({ dashboards: z.array(z.object({ code: z.string(), label: z.string(), widgets: z.array(z.object({
    ...widgetBase, kind: z.string(), asset: z.uuid().optional(), assets: z.array(z.uuid()).optional(),
    unit: z.string().nullable().optional() })) })) }),
  "operations-dashboards": z.object({ dashboards: z.array(z.object({ code: z.string(), label: z.string(), widgets: z.array(z.object({
    ...widgetBase, kind: z.string() })) })) }),
  "indicator-dashboards": z.object({ dashboards: z.array(z.object({ code: z.string(), label: z.string(), widgets: z.array(z.object({
    ...widgetBase, formula: z.string(), unit: z.string() })) })) }),
} as const;
export type DashboardGroup = keyof typeof dashboardGroups;

/* ---------- widget data payloads ---------- */
export const telemetryData = bounded(z.object({
  metric: z.string().optional(), value: z.union([z.number(), z.string(), z.boolean()]).nullable(),
  observed_at: z.string(), quality: z.string(), unit: z.string().nullable(), age_seconds: z.number().nullable().optional(),
}));
export const utilityPeriod = z.object({
  quantity: decimal, unit: z.string(), completeness: z.string(), start: z.string().optional(), end: z.string().optional(),
});
const quantityBucket = z.object({ start: z.string(), end: z.string(), quantity: decimal, completeness: z.string() });
export const rollupTotal = z.object({
  utility: z.string(), operation: z.string(), unit: z.string(), start: z.string(), end: z.string(),
  quantity: decimal, completeness: z.string(),
  sources: z.array(z.object({ device: z.string(), metric: z.string(), quantity: decimal, completeness: z.string(),
    converted_quantity: decimal.optional(), share_percent: decimal.optional(), site: z.string().optional() })).default([]),
  sites: z.array(z.object({ site: z.string(), quantity: decimal, completeness: z.string() })).default([]),
});
export const rollupTrend = z.object({ utility: z.string(), unit: z.string(), buckets: z.array(quantityBucket) });
export const emissionHistory = bounded(z.record(z.string(), z.unknown()));
export const equipmentData = z.object({
  kind: z.string(), value: decimal, unit: z.string().nullable(), completeness: z.string(),
  start: z.string().nullable().optional(), end: z.string().nullable().optional(),
  evaluated_at: z.string().nullable().optional(),
  sources: list(z.object({ role: z.string(), device: z.string(), quantity: decimal.optional(),
    unit: z.string().nullable().optional(), completeness: z.string(), observed_at: z.string().nullable().optional() })),
  roles: list(z.object({ role: z.string(), required: z.boolean(), state: z.string() })),
  comparison: z.array(z.object({ asset: z.string(), value: decimal, unit: z.string().nullable(), completeness: z.string() }))
    .nullable().optional(),
  buckets: z.array(z.object({ start: z.string(), end: z.string(), value: decimal, completeness: z.string() })).nullable().optional(),
});
export const operationsData = z.object({
  kind: z.string(), counts: z.record(z.string(), z.number()), complete: z.boolean().optional(),
  buckets: z.array(z.object({ start: z.string(), end: z.string(), count: z.number() })).optional(),
  items: z.array(z.object({ id: z.string(), device: z.string(), severity: z.string(), status: z.string(),
    last_triggered_at: z.string() })).optional(),
  truncated: z.boolean().optional(),
});
export const indicatorHistory = bounded(z.object({
  id: z.string(), start: z.string(), end: z.string(), value: decimal, quality: z.string(), unit: z.string(),
}));

/* ---------- operational resources ---------- */
export const alert = z.object({
  id: z.string(), rule: z.string(), site: z.string().nullable(), device: z.string().optional(), status: z.string(),
  severity: z.string(), title: z.string(), first_triggered_at: z.string(), last_triggered_at: z.string(),
  acknowledged_at: z.string().nullable(), resolved_at: z.string().nullable(),
});
export type Alert = z.infer<typeof alert>;
export const alertList = bounded(alert);
export const alertFeed = feed(alert);
export const alertEvents = bounded(z.object({
  event: z.string(), at: z.string(), numeric_value: decimal, state_value: z.string(),
}));
export const inbox = bounded(z.object({
  id: z.string(), alert: z.string(), event: z.string(), subject: z.string(), body: z.string(),
  read_at: z.string().nullable(), accepted_at: z.string(),
}));
export const inboxItem = inbox.shape.results.element;
export const workOrders = bounded(z.object({
  id: z.string(), asset: z.string(), plan: z.string().nullable(), assignee: z.string().nullable(), title: z.string(),
  priority: z.string(), status: z.string(), due_at: z.string(),
}));
export const workOrderFeed = feed(workOrders.shape.results.element);
export const devicePage = page(z.object({
  public_id: z.uuid(), code: z.string(), name: z.string(), status: z.string().optional(), is_active: z.boolean().optional(),
  site_name: z.string(), location_name: z.string().nullable().optional(), model_name: z.string(),
  last_seen_at: z.string().nullable().optional(), serial_number: z.string().optional(),
}));
export type Device = z.infer<typeof devicePage>["results"][number];
export const utilityPage = page(z.object({
  public_id: z.uuid(), code: z.string(), name: z.string(), description: z.string().optional(), is_active: z.boolean().optional(),
}));
export const equipmentDetail = z.object({
  id: z.string(), device: z.string(), site: z.string(), location: z.string().nullable(), system: z.string(),
  system_name: z.string(), utility: z.string(), template: z.string(), equipment_kind: z.string(),
  collection_active: z.boolean(),
  measurements: z.array(z.object({ id: z.string(), code: z.string(), semantic: z.string(), unit: z.string().nullable() })),
  measurements_truncated: z.boolean(),
});
export const equipmentRoles = z.array(z.object({
  role: z.string(), device: z.string(), measurement: z.string(), unit: z.string().nullable(),
}));
export const reportReceipt = z.object({ id: z.string() });
export const reportRun = z.object({
  id: z.string(), run_state: z.enum(["PENDING", "QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]),
  output_format: z.string(), artifact_id: z.string().nullable(),
});

/* ---------- workspace revisions (UI-06, v1.17.0-rc.1) ---------- */
const revision = z.object({
  public_id: z.uuid(), version: z.number().int(), published_at: z.string().nullable(), created_at: z.string(),
  definition: z.record(z.string(), z.unknown()),
});
export type Revision = z.infer<typeof revision>;
export const revisionState = z.object({ latest: revision.nullable(), published: revision.nullable() });
export const revisionSummary = revision;
