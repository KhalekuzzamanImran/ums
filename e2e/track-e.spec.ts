import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

/**
 * Track E browser acceptance. Driven by the Common UMS harness
 * (common-ums backend/tests/test_track_e_browser.py), which starts the vendor authority,
 * the backend over verified HTTPS, the real edge collector and this production build.
 * Every reading on these pages was delivered by the collector from its loopback BACnet
 * simulator; nothing is mocked and nothing is inserted into the database directly.
 *
 *   @live       after delivery, license import and alert evaluation
 *   @withdrawn  after credential revocation and the tenant's withdrawal of BMS features
 *
 *   UMS_TRACK_E_SEED      seed written by the harness (identifiers and user emails)
 *   UMS_TRACK_E_PASSWORD  synthetic password of the harness users
 */
type Seed = {
  tenant: string; organization: string; organization_name: string;
  foreign_tenant: string; foreign_organization: string; foreign_organization_name: string;
  device: string; device_name: string; zone_metric: string; supply_metric: string;
  dashboard: string; report: string; alert: string; alert_id: string;
  users: { operator: string; visitor: string; foreign: string };
};

const seedPath = process.env.UMS_TRACK_E_SEED;
const password = process.env.UMS_TRACK_E_PASSWORD ?? "";
const seed = (seedPath ? JSON.parse(readFileSync(seedPath, "utf8")) : {}) as Seed;
const artifacts = process.env.UMS_UI_ARTIFACTS ?? "e2e-artifacts";
const DASHBOARD_LABEL = "Track E plant";
const UNAVAILABLE = /not available|not published|no dashboard/i;
const READINGS = /20\.5|21\.5/;

test.skip(!seedPath || !password, "Run by the Common UMS Track E browser harness.");
// Synthetic credentials stay out of traces; screenshots are the evidence.
test.use({ trace: "off" });

async function signIn(page: Page, email: string, organization: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((url) => url.pathname === "/");
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText(organization);
}

/** A same-origin request through the frontend's backend proxy, in the signed-in session. */
async function api(page: Page, path: string, tenant: string, organization: string) {
  return page.evaluate(async ({ path, tenant, organization }) => {
    const response = await fetch(`/api/ums/${path}`, {
      headers: { "X-UMS-Request": "1", "X-Tenant-ID": tenant, "X-Organization-ID": organization },
    });
    let body: unknown = null;
    try { body = await response.json(); } catch { body = null; }
    return { status: response.status, body };
  }, { path, tenant, organization });
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `${artifacts}/track-e/${name}.png`, fullPage: true });
}

async function protocolRow(page: Page, protocol: string) {
  const table = page.getByRole("table", { name: "Protocol entitlements" });
  return table.getByRole("row").filter({ has: page.getByRole("rowheader", { name: protocol, exact: true }) });
}

test.describe("live", () => {
  test("operator sees the imported license: BACnet active, Modbus not licensed @live", async ({ page }) => {
    await signIn(page, seed.users.operator, seed.organization_name);
    await page.goto("/admin");
    await page.getByRole("tab", { name: "Licensing" }).click();
    await expect(page.getByTestId("license-state")).toHaveText("Valid");
    await expect(await protocolRow(page, "BACnet/IP")).toContainText("Active");
    await expect(await protocolRow(page, "Modbus TCP")).toContainText("Not in the signed license");
    await shot(page, "live-licensing");
  });

  test("operator reads the collector-delivered values, trend and alarm on the dashboard @live", async ({ page }) => {
    await signIn(page, seed.users.operator, seed.organization_name);
    await expect(page.getByRole("navigation", { name: "Primary" }).last().getByRole("link", { name: DASHBOARD_LABEL })).toBeVisible();
    await page.goto(`/dashboards/${seed.dashboard}`);
    await expect(page.getByRole("heading", { name: DASHBOARD_LABEL })).toBeVisible();
    await expect(page.getByText("Zone temperature", { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/20\.5/).first()).toBeVisible();
    await expect(page.getByText("Supply temperature", { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/21\.5/).first()).toBeVisible();
    await expect(page.getByText("Zone temperature trend").first()).toBeVisible();
    await expect(page.getByText("Active alarms").first()).toBeVisible();
    for (const widget of ["Zone temperature", "Supply temperature", "Zone temperature trend", "Active alarms"]) {
      await expect(page.getByRole("region", { name: widget, exact: true })).toBeVisible();
    }
    await expect(page.getByRole("region", { name: "Zone temperature", exact: true })).toContainText("20.5");
    await expect(page.getByRole("region", { name: "Supply temperature", exact: true })).toContainText("21.5");
    // The page shows exactly what the scoped read API returns for this device.
    const latest = await api(page, `bms/devices/${seed.device}/latest/`, seed.tenant, seed.organization);
    expect(latest.status).toBe(200);
    const values = ((latest.body as { results: { value: number }[] }).results).map((row) => Number(row.value)).sort();
    expect(values).toEqual([20.5, 21.5]);
    await shot(page, "live-dashboard");
  });

  test("operator acknowledges the alert raised from collector telemetry @live", async ({ page }) => {
    await signIn(page, seed.users.operator, seed.organization_name);
    await page.goto("/operations/alerts");
    const row = page.getByRole("row").filter({ hasText: seed.alert });
    await expect(row).toBeVisible();
    await expect(row).toContainText("Open");
    await row.click();
    const detail = page.getByRole("dialog");
    await expect(detail).toContainText(seed.alert);
    await detail.getByRole("button", { name: "Acknowledge" }).click();
    await expect(detail).toContainText("Acknowledged");
    await expect(detail.getByRole("button", { name: "Acknowledge" })).toBeDisabled();
    await shot(page, "live-alert-acknowledged");
  });

  test("operator runs the history report and downloads the private artifact @live", async ({ page }) => {
    await signIn(page, seed.users.operator, seed.organization_name);
    await page.goto("/reports");
    await page.getByLabel("Report", { exact: true }).selectOption({ label: seed.report });
    const measurement = page.getByLabel("Measurement");
    const option = measurement.locator("option").filter({ hasText: `${seed.device_name} · Zone temperature` });
    await expect(option).toHaveCount(1);
    await measurement.selectOption(await option.getAttribute("value") ?? "");
    await page.getByRole("button", { name: "Run report" }).click();
    const download = page.getByRole("button", { name: /Download CSV/ });
    await expect(download).toBeVisible({ timeout: 30_000 });
    const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
    const body = readFileSync(await file.path(), "utf8");
    expect(body).toContain("20.5");
    expect(body).not.toContain("21.5"); // the other measurement is not in this report
    await shot(page, "live-report");
  });

  test("a member without telemetry or alert access sees neither @live", async ({ page }) => {
    await signIn(page, seed.users.visitor, seed.organization_name);
    await expect(page.getByRole("navigation", { name: "Primary" }).last().getByRole("link", { name: DASHBOARD_LABEL })).toHaveCount(0);
    await page.goto(`/dashboards/${seed.dashboard}`);
    await expect(page.getByText(UNAVAILABLE).first()).toBeVisible();
    await expect(page.getByText(READINGS)).toHaveCount(0);
    // Enforced by the backend, not only hidden.
    expect([403, 404]).toContain((await api(page, `bms/devices/${seed.device}/latest/`, seed.tenant, seed.organization)).status);
    expect([403, 404]).toContain((await api(page, `alerts/instances/${seed.alert_id}/`, seed.tenant, seed.organization)).status);
    await shot(page, "live-unauthorized");
  });

  test("a member of another tenant cannot reach this tenant's data @live", async ({ page }) => {
    await signIn(page, seed.users.foreign, seed.foreign_organization_name);
    await expect(page.getByRole("navigation", { name: "Breadcrumb" })).not.toContainText(seed.organization_name);
    await page.goto(`/dashboards/${seed.dashboard}`);
    await expect(page.getByText(UNAVAILABLE).first()).toBeVisible();
    await expect(page.getByText(READINGS)).toHaveCount(0);
    for (const path of [`bms/devices/${seed.device}/latest/`, "admin/entitlements/", `alerts/instances/${seed.alert_id}/`]) {
      expect([403, 404]).toContain((await api(page, path, seed.tenant, seed.organization)).status);
    }
    // Its own scope works, so the refusals above are about tenancy, not a broken session.
    expect((await api(page, "admin/entitlements/", seed.foreign_tenant, seed.foreign_organization)).status).toBe(200);
    await shot(page, "live-cross-tenant");
  });
});

test.describe("withdrawn", () => {
  test("after the tenant withdraws BMS features the readings are unavailable @withdrawn", async ({ page }) => {
    await signIn(page, seed.users.operator, seed.organization_name);
    await page.goto("/admin");
    await page.getByRole("tab", { name: "Licensing" }).click();
    await expect(page.getByTestId("license-state")).toHaveText("Valid");
    await expect(await protocolRow(page, "BACnet/IP")).toContainText("Not enabled for this tenant");
    await shot(page, "withdrawn-licensing");
    // The BMS dashboard leaves the navigation; a direct visit keeps only widgets whose data
    // is still readable. Alerts stay licensed and selected, so the alarm widget keeps working.
    await expect(page.getByRole("navigation", { name: "Primary" }).last().getByRole("link", { name: DASHBOARD_LABEL })).toHaveCount(0);
    await page.goto(`/dashboards/${seed.dashboard}`);
    await expect(page.getByRole("region", { name: "Active alarms" })).toBeVisible();
    for (const widget of ["Zone temperature", "Supply temperature", "Zone temperature trend"]) {
      await expect(page.getByRole("region", { name: widget, exact: true })).toHaveCount(0);
    }
    await expect(page.getByText(READINGS)).toHaveCount(0);
    expect([403, 404]).toContain((await api(page, `bms/devices/${seed.device}/latest/`, seed.tenant, seed.organization)).status);
    await shot(page, "withdrawn-dashboard");
  });
});
