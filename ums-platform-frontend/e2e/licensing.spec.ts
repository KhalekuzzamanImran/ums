import { expect, test } from "@playwright/test";
import { artifacts, seed, signIn, users } from "./fixtures";

/**
 * License and protocol entitlement visibility (backend v1.24.0-rc.3) against the real
 * isolated backend. The UI-04 seed signs a synthetic license for alerts, business,
 * maintenance, notifications and utility only, so no edge protocol is licensed. The
 * backend switch TENANT_ENTITLEMENTS_API_ENABLED must be on.
 */
const PROTOCOLS = ["BACnet/IP", "Modbus TCP", "Modbus RTU", "Modbus RTU over TCP", "SNMP polling", "SNMP events", "MQTT"];

async function proxied(page: import("@playwright/test").Page, method: string) {
  return page.evaluate(async ({ method, tenant, organization }) => (await fetch("/api/ums/admin/entitlements/", {
    method, headers: { "X-UMS-Request": "1", "X-Tenant-ID": tenant, "X-Organization-ID": organization, "Content-Type": "application/json" },
    ...(method === "GET" ? {} : { body: "{}" }),
  })).status, { method, tenant: seed.tenant, organization: seed.organization });
}

test("tenant admin sees the license state and why each protocol is unavailable", async ({ page }, info) => {
  await signIn(page, users.admin);
  await page.goto("/admin");
  await page.getByRole("tab", { name: "Licensing" }).click();
  await expect(page.getByTestId("license-state")).toHaveText("Valid");
  const table = page.getByRole("table", { name: "Protocol entitlements" });
  for (const protocol of PROTOCOLS) {
    const row = table.getByRole("row").filter({ has: page.getByRole("rowheader", { name: protocol, exact: true }) });
    await expect(row).toContainText("Not in the signed license");
  }
  await expect(page.getByText(/Permitted now: .*Ingestion/)).toBeVisible();
  // Read-only: there is no control to change licensing, and the proxy refuses writes.
  await expect(page.getByRole("button", { name: /renew|install|enable|activate/i })).toHaveCount(0);
  expect(await proxied(page, "GET")).toBe(200);
  expect(await proxied(page, "POST")).toBe(404);
  // The panel is settled (assertions above); the page keeps polling, so networkidle never arrives.
  await page.screenshot({ path: `${artifacts}/${info.project.name}/licensing-entitlements.png`, fullPage: true });
});

test("a member without organization-wide settings access never sees licensing", async ({ page }) => {
  await signIn(page, users.operator);
  await page.goto("/admin");
  // Settled: the administration probe has answered and the tab strip has rendered.
  await expect(page.getByRole("tab", { name: "Members" })).toBeVisible();
  await page.waitForLoadState("load");
  await expect(page.getByRole("tab", { name: "Licensing" })).toHaveCount(0);
  // Enforced by the backend, not only hidden.
  expect(await proxied(page, "GET")).toBe(403);
});
