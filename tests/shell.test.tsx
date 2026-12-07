// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Sidebar, ShellProvider } from "@/components/shell/sidebar";
import { WorkspaceSelector, useDefaultWorkspace } from "@/components/workspace/workspace-selector";
import { useWorkspace } from "@/lib/workspace";
import { IDS, mockApi, renderWithProviders, route, selectWorkspace } from "@/test/harness";

vi.mock("next/navigation", () => ({ usePathname: () => "/operations/alerts", useRouter: () => ({ push: vi.fn() }) }));

const page = <T,>(results: T[]) => ({ count: results.length, next: null, results });
const tenants = (list: { public_id: string; code: string; name: string }[]) => route("GET", "auth/me/tenants/", () => ({ body: { tenants: list, truncated: false } }));
const orgs = route("GET", "organizations/", (call) => ({ body: page(call.headers.get("X-Tenant-ID") === IDS.tenantA
  ? [{ public_id: IDS.orgA, code: "A", name: "Alpha Org" }] : [{ public_id: IDS.orgB, code: "B", name: "Beta Org" }]) }));
const hierarchy = [
  route("GET", "organization-units/", () => ({ body: page([{ public_id: IDS.concern, parent: null, type: "CONCERN", code: "C", name: "Knit Concern" }]) })),
  route("GET", "sites/", () => ({ body: page([{ public_id: IDS.site, concern: IDS.concern, code: "F1", name: "Factory One" }]) })),
  route("GET", "locations/", () => ({ body: page([{ public_id: IDS.building, site: IDS.site, parent_location: null, code: "B1", name: "Building 1", location_type: "building" }]) })),
];

function Probe() {
  const { selection } = useWorkspace();
  useDefaultWorkspace();
  return <output data-testid="selection">{JSON.stringify(selection)}</output>;
}

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
});

describe("tenant discovery and workspace selection", () => {
  it("selects the only discovered tenant and organization by default", async () => {
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, ...hierarchy);
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.orgA));
  });

  it("lists multiple tenants without choosing, and switching tenant purges the other tenant's cache", async () => {
    const api = mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }, { public_id: IDS.tenantB, code: "b", name: "Beta" }]), orgs, ...hierarchy);
    const user = userEvent.setup();
    const { client } = renderWithProviders(<><WorkspaceSelector /><Probe /></>);
    await user.click(screen.getByRole("button", { name: "Select workspace" }));
    const list = await screen.findByRole("region", { name: "Tenants" });
    expect(within(list).getByText("Alpha")).toBeInTheDocument();
    expect(screen.getByTestId("selection")).toHaveTextContent("{}");
    await user.click(within(list).getByText("Alpha"));
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.orgA));
    expect(client.getQueryCache().findAll().some((q) => q.queryKey[2] === IDS.tenantA)).toBe(true);
    await user.click(within(screen.getByRole("region", { name: "Tenants" })).getByText("Beta"));
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.orgB));
    expect(client.getQueryCache().findAll().some((q) => q.queryKey[2] === IDS.tenantA)).toBe(false);
    // Every organization-scoped request carried the selected tenant only.
    for (const call of api.calls.filter((c) => c.path === "organizations/")) expect([IDS.tenantA, IDS.tenantB]).toContain(call.headers.get("X-Tenant-ID"));
  });

  it("drops a restored tenant that is no longer discoverable (membership revoked)", async () => {
    selectWorkspace({ tenant: IDS.tenantB, organization: IDS.orgB });
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, ...hierarchy);
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.tenantA));
    expect(screen.getByTestId("selection")).not.toHaveTextContent(IDS.tenantB);
  });

  it("falls back to tenant entry only while discovery is disabled (404)", async () => {
    mockApi(orgs, ...hierarchy);
    const user = userEvent.setup();
    renderWithProviders(<><WorkspaceSelector /><Probe /></>);
    await user.click(screen.getByRole("button", { name: "Select workspace" }));
    const input = await screen.findByLabelText("Tenant identifier");
    await user.type(input, "not-a-uuid");
    expect(screen.getByRole("button", { name: "Open tenant" })).toBeDisabled();
    await user.clear(input);
    await user.type(input, IDS.tenantA);
    await user.click(screen.getByRole("button", { name: "Open tenant" }));
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.tenantA));
  });

  it("narrows to a site from the hierarchy tree with keyboard", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, ...hierarchy);
    const user = userEvent.setup();
    renderWithProviders(<><WorkspaceSelector /><Probe /></>);
    await user.click(screen.getByRole("button", { name: "Select workspace" }));
    const tree = await screen.findByRole("tree", { name: "Location hierarchy" });
    const expand = within(tree).getByRole("button", { name: "Expand Knit Concern" });
    expand.focus();
    await user.keyboard("{Enter}");
    await user.click(within(tree).getByText("Factory One"));
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.site));
  });
});

describe("site-scoped roles", () => {
  it("opens the only readable site when organization units are forbidden and shows it in the tree", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs,
      route("GET", "organization-units/", () => ({ status: 403, body: { error: { details: { detail: "denied" } } } })),
      route("GET", "sites/", () => ({ body: page([{ public_id: IDS.site, concern: IDS.concern, code: "F1", name: "Factory One" }]) })),
      route("GET", "locations/", () => ({ body: page([]) })));
    const user = userEvent.setup();
    renderWithProviders(<><Probe /><WorkspaceSelector /></>);
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.site));
    await user.click(screen.getByRole("button", { name: "Select workspace" }));
    const tree = await screen.findByRole("tree", { name: "Location hierarchy" });
    expect(within(tree).getByText("Factory One")).toBeInTheDocument();
  });

  it("builds the workspace from discovery for an operator without site-view, never requesting the resource lists", async () => {
    const legacy = ["organizations/", "organization-units/", "sites/", "locations/"];
    const api = mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]),
      route("GET", "auth/me/workspaces/", () => ({ body: { truncated: false, organizations: [{
        id: IDS.orgA, code: "A", name: "Alpha Org", access: "RESTRICTED", truncated: false, units: [],
        sites: [{ id: IDS.site, code: "F1", name: "Factory One", parent: null, granted: false }],
        locations: [{ id: IDS.building, code: "B1", name: "Building 1", parent: null, granted: true, site: IDS.site }],
      }] } })),
      ...legacy.map((path) => route("GET", path, () => ({ status: 403, body: { error: { details: { detail: "denied" } } } }))));
    const user = userEvent.setup();
    renderWithProviders(<><Probe /><WorkspaceSelector /></>);
    await waitFor(() => expect(screen.getByTestId("selection")).toHaveTextContent(IDS.site));
    await user.click(screen.getByRole("button", { name: "Select workspace" }));
    const tree = await screen.findByRole("tree", { name: "Location hierarchy" });
    expect(within(tree).getByText("Factory One")).toBeInTheDocument();
    expect(api.calls.filter((call) => legacy.includes(call.path))).toEqual([]);
  });
});

describe("backend-generated navigation", () => {
  const nav = route("GET", "workspace/navigation/", () => ({ body: { items: [
    { code: "template_group.utilities", label: "Utilities", icon: "utility", route: null, children: [
      { code: "template.electricity", label: "Electricity", icon: "utility", route: "utility", children: [] },
      { code: "template.steam", label: "Steam", icon: "utility", route: "utility", children: [] },
      { code: "futuristic", label: "Quantum", icon: "chart", route: "quantum_route", children: [] }] },
    { code: "alerts", label: "Alarms", icon: "alarm", route: "operations", children: [] }] } }));

  it("renders configured entries, nests them, highlights the active route and disables unknown routes", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    // Only Electricity has a readable dashboard in this scope, so Steam is not offered.
    const readable = route("GET", "workspace/dashboards/", () => ({ body: { dashboards: [{ code: "electricity", label: "Electricity", widgets: [] }] } }));
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, nav, readable, ...hierarchy);
    renderWithProviders(<ShellProvider><Sidebar /></ShellProvider>);
    const primary = await screen.findByRole("navigation", { name: "Primary" });
    expect(await within(primary).findByRole("link", { name: "Electricity" })).toHaveAttribute("href", "/dashboards/electricity");
    await waitFor(() => expect(within(primary).queryByRole("link", { name: "Steam" })).toBeNull());
    expect(within(primary).getByRole("link", { name: "Alarms" })).toHaveAttribute("aria-current", "page");
    expect(within(primary).queryByRole("link", { name: /Quantum/ })).toBeNull();
    expect(within(primary).getByText("Quantum").closest("[aria-disabled]")).toHaveAttribute("aria-disabled", "true");
  });

  it("shows modules only when their API answers in this scope", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, nav, ...hierarchy,
      route("GET", "devices/", () => ({ body: page([]) })),
      route("GET", "alerts/instances/", () => ({ status: 403, body: { detail: "denied" } })));
    renderWithProviders(<ShellProvider><Sidebar /></ShellProvider>);
    const primary = await screen.findByRole("navigation", { name: "Primary" });
    expect(await within(primary).findByRole("link", { name: "Devices & Meters" })).toBeInTheDocument();
    expect(within(primary).queryByRole("link", { name: "Alarms & Events" })).toBeNull();
  });

  it("collapses to an icon-only sidebar with labelled controls", async () => {
    selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
    mockApi(tenants([{ public_id: IDS.tenantA, code: "a", name: "Alpha" }]), orgs, nav, ...hierarchy);
    const user = userEvent.setup();
    renderWithProviders(<ShellProvider><Sidebar /></ShellProvider>);
    await user.click(screen.getAllByRole("button", { name: "Collapse sidebar" })[0]);
    expect(window.localStorage.getItem("ums.sidebar")).toBe("compact");
    expect(screen.getAllByRole("button", { name: "Expand sidebar" }).length).toBeGreaterThan(0);
  });
});
