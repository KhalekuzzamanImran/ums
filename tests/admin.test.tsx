// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AdminPage from "@/app/(platform)/admin/page";
import { groupPermissions, membershipProblems, protocolReason, toInstant } from "@/lib/admin";
import { IDS, mockApi, renderWithProviders, route, selectWorkspace } from "@/test/harness";

vi.mock("next/navigation", () => ({ usePathname: () => "/admin", useRouter: () => ({ push: vi.fn() }) }));

const ROLE = "b0000000-0000-4000-8000-000000000001";
const MEMBERSHIP = "c0000000-0000-4000-8000-000000000001";
const settings = route("GET", "admin/organization/", () => ({ body: { id: IDS.orgA, code: "A", name: "Alpha Org", description: "", timezone: "UTC" } }));
const roles = route("GET", "admin/roles/", () => ({ body: { results: [
  { id: ROLE, code: "READER", name: "Reader", description: "", system: false, active: true, permissions: ["devices.view_device"], members: 1 },
] } }));
const member = {
  id: MEMBERSHIP, user: { id: IDS.user, email: "target@example.test", name: "", active: true },
  role: { id: ROLE, code: "READER", name: "Reader" }, scope: { level: "site", id: IDS.site, name: "Factory One" },
  valid_from: null, valid_to: null, current: true,
};
const memberships = route("GET", "admin/memberships/", () => ({ body: { results: [member], page: 1, has_next: false } }));
const workspaces = route("GET", "auth/me/workspaces/", () => ({ body: { truncated: false, organizations: [{
  id: IDS.orgA, code: "A", name: "Alpha Org", access: "ORGANIZATION", truncated: false, units: [],
  sites: [{ id: IDS.site, code: "F1", name: "Factory One", parent: null, granted: true }], locations: [],
}] } }));

beforeEach(() => {
  window.sessionStorage.clear();
  selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA, site: IDS.site });
});

describe("administration page (UI-14)", () => {
  it("keeps the descriptive overview while the administration API is absent (404)", async () => {
    mockApi();
    renderWithProviders(<AdminPage />);
    expect((await screen.findAllByText("No tenant API")).length).toBe(2);
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("adds a member in organization context after validating the form", async () => {
    const api = mockApi(settings, roles, memberships, workspaces,
      route("POST", "admin/memberships/", () => ({ status: 201, body: { ...member, id: "c0000000-0000-4000-8000-000000000002" } })));
    const user = userEvent.setup();
    renderWithProviders(<AdminPage />);
    expect(await screen.findByText("target@example.test")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add member" }));
    const dialog = await screen.findByRole("dialog", { name: "Add member" });
    await user.click(within(dialog).getByRole("button", { name: "Add member" }));
    expect(within(dialog).getByText("Enter the member's email address.")).toBeInTheDocument();
    expect(api.calls.filter((call) => call.method === "POST")).toEqual([]);
    await user.type(within(dialog).getByLabelText("Email"), "new@example.test");
    await user.selectOptions(within(dialog).getByLabelText("Role"), ROLE);
    await user.selectOptions(within(dialog).getByLabelText("Scope"), `site:${IDS.site}`);
    await user.click(within(dialog).getByRole("button", { name: "Add member" }));
    await waitFor(() => expect(api.calls.some((call) => call.method === "POST")).toBe(true));
    const post = api.calls.find((call) => call.method === "POST")!;
    expect(post.body).toEqual({ email: "new@example.test", role: ROLE, scope: { level: "site", id: IDS.site } });
    // Administration is organization-wide: the selected site is not sent as context.
    expect(post.headers.get("X-Organization-ID")).toBe(IDS.orgA);
    expect(post.headers.get("X-Site-ID")).toBeNull();
    expect(post.headers.get("X-UMS-Request")).toBe("1");
  });

  it("shows the service's refusal instead of assuming success", async () => {
    mockApi(settings, roles, memberships, workspaces,
      route("POST", `admin/memberships/${MEMBERSHIP}/revoke/`, () => ({ status: 403, body: { error: { details: { detail: "You cannot change your own access." } } } })));
    const user = userEvent.setup();
    renderWithProviders(<AdminPage />);
    await user.click(await screen.findByRole("button", { name: "Revoke" }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke access" });
    await user.click(within(dialog).getByRole("button", { name: "Revoke access" }));
    expect(await within(dialog).findByText("You do not have permission to access this resource.")).toBeInTheDocument();
    expect(screen.getByText("target@example.test")).toBeInTheDocument();
  });

  it("creates a role from the permissions the caller may assign", async () => {
    const api = mockApi(settings, roles, memberships, workspaces,
      route("GET", "admin/permissions/", () => ({ body: { results: [
        { code: "devices.view_device", name: "Can view device" }, { code: "alerts.view_alertinstance", name: "Can view alert instance" },
      ] } })),
      route("POST", "admin/roles/", (call) => ({ status: 201, body: { id: ROLE, code: "VIEWER", name: "Viewer", description: "", system: false, active: true,
        permissions: (call.body as { permissions: string[] }).permissions, members: 0 } })));
    const user = userEvent.setup();
    renderWithProviders(<AdminPage />);
    await user.click(await screen.findByRole("tab", { name: "Roles" }));
    await user.click(await screen.findByRole("button", { name: "New role" }));
    const dialog = await screen.findByRole("dialog", { name: "New role" });
    await user.type(within(dialog).getByLabelText("Code"), "viewer");
    await user.type(within(dialog).getByLabelText("Name"), "Viewer");
    await user.click(await within(dialog).findByLabelText("Can view device"));
    await user.click(within(dialog).getByRole("button", { name: "Create role" }));
    await waitFor(() => expect(api.calls.some((call) => call.method === "POST" && call.path === "admin/roles/")).toBe(true));
    expect(api.calls.find((call) => call.path === "admin/roles/" && call.method === "POST")!.body)
      .toEqual({ code: "viewer", name: "Viewer", description: "", permissions: ["devices.view_device"] });
  });
});

describe("licensing visibility (v1.24.0-rc.3)", () => {
  const row = (protocol: string, licensed: boolean, selected: boolean, active: boolean) =>
    ({ protocol, feature: "f", licensed, selected, active });
  const entitlements = route("GET", "admin/entitlements/", () => ({ body: {
    license_state: "GRACE", expires_at: "2026-12-01T00:00:00Z", grace_days: 7,
    permitted_operations: ["collection", "ingestion", "license_recovery"],
    protocols: [row("BACNET_IP", true, true, true), row("MODBUS_TCP", true, false, false), row("MQTT", false, true, false)],
  } }));

  it("shows license state and why each protocol is or is not active, read-only", async () => {
    const api = mockApi(settings, roles, memberships, workspaces, entitlements);
    const user = userEvent.setup();
    renderWithProviders(<AdminPage />);
    await user.click(await screen.findByRole("tab", { name: "Licensing" }));
    expect(await screen.findByTestId("license-state")).toHaveTextContent("Grace");
    const table = screen.getByRole("table", { name: "Protocol entitlements" });
    expect(within(table).getByRole("row", { name: /BACnet\/IP/ })).toHaveTextContent("Active");
    expect(within(table).getByRole("row", { name: /Modbus TCP/ })).toHaveTextContent("Not enabled for this tenant");
    expect(within(table).getByRole("row", { name: /MQTT/ })).toHaveTextContent("Not in the signed license");
    expect(screen.queryByRole("button", { name: /renew|install|enable/i })).toBeNull();
    expect(api.calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it("hides the licensing tab while its release switch answers 404", async () => {
    mockApi(settings, roles, memberships, workspaces);
    renderWithProviders(<AdminPage />);
    expect(await screen.findByRole("tab", { name: "Members" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Licensing" })).toBeNull();
  });

  it("explains an expired license as read-only history", () => {
    expect(protocolReason(row("SNMP", true, true, false), "EXPIRED")).toBe("License expired: read-only history only");
    expect(protocolReason(row("SNMP", true, true, false), "REVOKED")).toBe("License revoked");
  });
});

describe("administration helpers", () => {
  it("validates membership input and sends offset-qualified instants", () => {
    const now = Date.parse("2026-12-07T00:00:00Z");
    expect(membershipProblems({ email: "x", role: "", validTo: "2026-12-06T00:00" }, now)).toEqual({
      email: "Enter the member's email address.", role: "Choose a role.", validTo: "The end must be in the future.",
    });
    expect(membershipProblems({ email: "a@b.test", role: ROLE, validTo: "" }, now)).toEqual({});
    expect(toInstant("")).toBeNull();
    expect(toInstant("2026-12-08T10:00")).toMatch(/Z$/);
  });

  it("groups assignable permissions by application", () => {
    expect(groupPermissions([{ code: "reports.add_reportrun", name: "r" }, { code: "alerts.view_alertinstance", name: "a" }]).map(([app]) => app))
      .toEqual(["alerts", "reports"]);
  });
});
