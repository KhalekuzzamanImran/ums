// @vitest-environment jsdom
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardEditor } from "@/components/dashboard/dashboard-editor";
import { IDS, mockApi, renderWithProviders, route, selectWorkspace } from "@/test/harness";

// The grid library measures layout with real DOM geometry; render its children directly.
vi.mock("react-grid-layout", () => ({
  default: ({ children }: { children: React.ReactNode }) => <div data-testid="grid">{children}</div>,
  useContainerWidth: () => ({ width: 1200, containerRef: { current: null }, mounted: true }),
}));
vi.mock("@/components/charts/echart", () => ({ EChart: () => null, baseOption: () => ({}) }));

const definition = { navigation: [], dashboards: [{ code: "main", label: "Main", widgets: [
  { code: "power", label: "Active load", kind: "kpi", device: IDS.device, metric: IDS.metric, x: 0, y: 0, width: 3, height: 2 },
  { code: "trend", label: "Load trend", kind: "line", device: IDS.device, metric: IDS.metric, x: 3, y: 0, width: 6, height: 4 },
] }] };
const revision = (version: number, published: boolean, def: unknown = definition) => ({
  public_id: `c0000000-0000-4000-8000-00000000000${version}`, version, published_at: published ? "2026-01-01T00:00:00Z" : null,
  created_at: "2026-01-01T00:00:00Z", definition: def });

beforeEach(() => {
  window.sessionStorage.clear();
  selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
});

function api(post: (body: { definition: typeof definition; base_version: number | null; publish: boolean }) => { status: number; body: unknown }) {
  return mockApi(
    route("GET", "workspace/revisions/", () => ({ body: { latest: revision(4, true), published: revision(4, true) } })),
    route("POST", "workspace/revisions/", (call) => post(call.body as never)),
    route("GET", /widgets/, () => ({ body: { results: [], truncated: false } })),
  );
}

describe("dashboard editor", () => {
  it("saves a draft with the loaded base version and keeps it distinct from publication", async () => {
    const calls = api((body) => ({ status: 201, body: revision(5, body.publish, body.definition) }));
    const user = userEvent.setup();
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Taller Active load" }));
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Save draft/ }));
    expect(await screen.findByText(/Draft saved as version 5/)).toBeInTheDocument();
    const post = calls.calls.find((c) => c.method === "POST")!;
    expect(post.body).toMatchObject({ base_version: 4, publish: false });
    expect((post.body as { definition: typeof definition }).definition.dashboards[0].widgets[0].height).toBe(3);
    expect(post.headers.get("X-Organization-ID")).toBe(IDS.orgA);
    expect(post.headers.get("X-UMS-Request")).toBe("1");
  });

  it("publishes and reports the published version", async () => {
    const calls = api((body) => ({ status: 201, body: revision(5, body.publish, body.definition) }));
    const user = userEvent.setup();
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    await user.click(await screen.findByRole("button", { name: /Publish/ }));
    expect(await screen.findByText("Published as version 5.")).toBeInTheDocument();
    expect(calls.calls.find((c) => c.method === "POST")!.body).toMatchObject({ publish: true });
  });

  it("handles a concurrent revision conflict without claiming success", async () => {
    api(() => ({ status: 409, body: { detail: "The workspace changed since this revision was loaded.", latest_version: 6 } }));
    const user = userEvent.setup();
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Move down Load trend" }));
    await user.click(screen.getByRole("button", { name: /Save draft/ }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("version 6");
    expect(screen.queryByText(/Draft saved/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: /Load latest/ })).toBeInTheDocument();
  });

  it("surfaces backend validation errors and blocks overlapping moves", async () => {
    api(() => ({ status: 400, body: { definition: ["Widget binding is outside the organization or device model."] } }));
    const user = userEvent.setup();
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Move right Active load" }));
    expect(screen.getByText(/overlaps another widget/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Publish/ }));
    expect(await screen.findByText(/Not saved: Widget binding is outside/)).toBeInTheDocument();
  });

  it("removes and re-adds widgets from validated bindings, and discards changes", async () => {
    api((body) => ({ status: 201, body: revision(5, body.publish, body.definition) }));
    const user = userEvent.setup();
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Remove Active load" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Remove/ }));
    expect(screen.queryAllByText("Active load")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: /Add widget/ }));
    const dialog = screen.getByRole("dialog");
    await user.selectOptions(within(dialog).getByLabelText("Measurement"), `${IDS.device}:${IDS.metric}`);
    await user.type(within(dialog).getByLabelText("Label"), "Load area");
    await user.click(within(dialog).getByRole("button", { name: /Add/ }));
    expect((await screen.findAllByText("Load area")).length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: /Discard/ }));
    expect(screen.getAllByText("Active load").length).toBeGreaterThan(0);
    expect(screen.queryAllByText("Load area")).toHaveLength(0);
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("explains when editing is not authorized", async () => {
    mockApi(route("GET", "workspace/revisions/", () => ({ status: 403, body: { detail: "Platform administrator required." } })));
    renderWithProviders(<DashboardEditor code="main" onExit={() => {}} />);
    expect(await screen.findByText("Dashboard editing is not available")).toBeInTheDocument();
  });
});
