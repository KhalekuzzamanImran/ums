// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import UtilitiesPage from "@/app/(platform)/utilities/page";
import { IDS, mockApi, renderWithProviders, route, selectWorkspace } from "@/test/harness";

vi.mock("next/navigation", () => ({ usePathname: () => "/utilities", useRouter: () => ({ push: vi.fn() }) }));

const ELECTRICITY = "90000000-0000-4000-8000-000000000001";
const STEAM = "90000000-0000-4000-8000-000000000002";
const page = <T,>(results: T[]) => ({ count: results.length, next: null, results });
const catalog = route("GET", "catalog/utilities/", () => ({ body: page([
  { public_id: ELECTRICITY, code: "ELECTRICITY", name: "Electricity", description: "", is_active: true },
  { public_id: STEAM, code: "STEAM", name: "Steam", description: "", is_active: true },
]) }));
const navigation = route("GET", "workspace/navigation/", () => ({ body: { items: [
  { code: "template.steam_main", label: "Steam", icon: "utility", route: "utility", children: [] },
] } }));
const readable = route("GET", "workspace/dashboards/", () => ({ body: { dashboards: [{ code: "steam_main", label: "Steam", widgets: [] }] } }));

beforeEach(() => {
  window.sessionStorage.clear();
  selectWorkspace({ tenant: IDS.tenantA, organization: IDS.orgA });
});

describe("utility overview (UI-12)", () => {
  it("links utilities to the dashboards the service maps, not to similarly named entries", async () => {
    mockApi(catalog, navigation, readable, route("GET", "workspace/utility-dashboards/", () => ({ body: { results: [
      { utility: { id: ELECTRICITY, code: "ELECTRICITY", name: "Electricity", description: "" },
        dashboards: [{ code: "power", label: "Main power", template: "electricity" }] },
      { utility: { id: STEAM, code: "STEAM", name: "Steam", description: "" }, dashboards: [] },
    ] } })));
    renderWithProviders(<UtilitiesPage />);
    const link = await screen.findByRole("link", { name: /Open Main power/ });
    expect(link).toHaveAttribute("href", "/dashboards/power");
    // A navigation entry labelled "Steam" is not a mapping: the service mapped none.
    expect(await screen.findByText("No dashboard configured in this scope")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Open Steam/ })).toBeNull();
  });

  it("falls back to label matching only while the mapping route is absent (404)", async () => {
    mockApi(catalog, navigation, readable);
    renderWithProviders(<UtilitiesPage />);
    expect(await screen.findByRole("link", { name: /Open Steam/ })).toHaveAttribute("href", "/dashboards/steam_main");
  });

  it("reports a failing mapping instead of guessing", async () => {
    mockApi(catalog, navigation, route("GET", "workspace/utility-dashboards/", () => ({ status: 403, body: { error: { details: { detail: "denied" } } } })));
    renderWithProviders(<UtilitiesPage />);
    expect((await screen.findAllByText("Dashboards unavailable")).length).toBe(2);
  });
});
