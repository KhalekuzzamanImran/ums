import { expect, test } from "@playwright/test";
import { navigation, seed, shot, signIn, users } from "./fixtures";

// UI-04 browser qualification against the isolated backend. Each test signs in as a
// synthetic user and asserts behavior the backend authorizes; nothing is mocked.

test("rejects invalid credentials without revealing which field was wrong", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(users.analyst);
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("#login-message")).toContainText(/email address or password is incorrect/i);
  await expect(page).toHaveURL(/\/login/);
});

test("an expired access cookie and refused refresh end the session", async ({ page, context }, info) => {
  test.skip(info.project.name !== "desktop", "Cookie lifecycle is browser-independent.");
  await signIn(page, users.analyst);
  const original = (await context.cookies()).find((cookie) => cookie.name === "ums_refresh");
  expect(original).toBeDefined();
  await context.clearCookies({ name: "ums_access" });
  await context.addCookies([{ ...original!, value: "invalid-qualification-refresh" }]);
  await page.goto("/dashboards/electricity");
  await expect(page).toHaveURL(/\/login\?login=expired/);
  expect((await context.cookies()).filter(({ name }) => name === "ums_access" || name === "ums_refresh")).toHaveLength(0);
});

test("keeps tokens out of browser script and rejects cross-origin writes", async ({ page }) => {
  await signIn(page, users.analyst);
  const cookies = await page.evaluate(() => document.cookie);
  expect(cookies).not.toContain("ums_access");
  expect(cookies).not.toContain("ums_refresh");
  // The proxy refuses state-changing requests without the same-origin request header.
  const status = await page.evaluate(async () => (await fetch("/api/ums/reports/runs", { method: "POST", body: "{}" })).status);
  expect(status).toBe(403);
});

test("analyst: discovered workspace, backend navigation and live readings", async ({ page }, info) => {
  await signIn(page, users.analyst);
  // Single tenant and organization are selected automatically from tenant discovery.
  const nav = await navigation(page);
  await expect(page.getByRole("button", { name: "Select workspace" }).filter({ visible: true }).first()).toContainText("Scenario B");
  for (const entry of ["Electricity", "Executive", "Steam", "Alarms & Events"]) await expect(nav.getByRole("link", { name: entry })).toBeVisible();
  if (info.project.name === "mobile") await shot(page, info.project.name, "navigation-drawer");
  await page.keyboard.press("Escape");
  await expect(page.getByText("Genset energy").first()).toBeVisible();
  // Precondition, asked of the backend for the overview's own window (last 24 whole hours):
  // a stale synthetic meter yields a null quantity, which the UI correctly refuses to invent.
  // Keep the seed running with --follow during long runs (e2e/README.md).
  const period = await page.evaluate(async ({ tenant, organization }) => {
    const end = new Date(Math.floor(Date.now() / 3_600_000) * 3_600_000);
    const start = new Date(end.getTime() - 24 * 3_600_000);
    const query = new URLSearchParams({ start: start.toISOString(), end: end.toISOString() });
    const response = await fetch(`/api/ums/workspace/dashboards/electricity/widgets/genset_energy/?${query}`, {
      headers: { "X-UMS-Request": "1", "X-Tenant-ID": tenant, "X-Organization-ID": organization },
    });
    return response.json();
  }, { tenant: seed.tenant, organization: seed.organization });
  expect(period.completeness, `synthetic genset readings are stale for ${period.start}..${period.end}`).toBe("COMPLETE");
  await expect(page.getByText(/kWh/).first()).toBeVisible();
  await shot(page, info.project.name, "overview-analyst");

  await page.goto("/dashboards/executive");
  await expect(page.getByRole("heading", { name: "Executive" })).toBeVisible();
  await expect(page.getByText("Energy", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/2 metered sources/)).toBeVisible();
  await expect(page.getByText("Edit dashboard")).toHaveCount(0); // not a platform administrator
  await shot(page, info.project.name, "dashboard-executive");
});

test("analyst: alarms come from the organization feed with the generated alert", async ({ page }, info) => {
  await signIn(page, users.analyst);
  await page.goto("/operations/alerts");
  const row = page.getByRole("row").filter({ hasText: "High genset energy" });
  await expect(row).toBeVisible();
  await expect(row).toContainText("Open");
  await expect(page.getByText(/alert(s)? from the last 7 days/)).toBeVisible();
  await row.click();
  await expect(page.getByRole("dialog")).toContainText("High genset energy");
  await shot(page, info.project.name, "alarms-detail");
});

test("operator: site-scoped access hides organization-wide dashboards", async ({ page }, info) => {
  await signIn(page, users.operator);
  // A site-granted operator opens its site by default, shown in the breadcrumb.
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Factory A");
  const nav = await navigation(page);
  await expect(nav.getByRole("link", { name: "Electricity" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Executive" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Steam" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.goto("/dashboards/executive");
  await expect(page.getByText(/not available|not published|no dashboard/i).first()).toBeVisible();
  await page.goto("/dashboards/electricity");
  await expect(page.getByText("Genset energy").first()).toBeVisible();
  await shot(page, info.project.name, "dashboard-electricity-operator");
});

test("analyst: runs an authorized report and downloads the private artifact", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "Report generation is exercised once.");
  await signIn(page, users.analyst);
  await page.goto("/reports");
  // With report discovery (UI-10) the definition is chosen by name; without it, by identifier.
  const discovered = page.getByLabel("Report", { exact: true });
  await expect(discovered.or(page.getByLabel("Report definition"))).toBeVisible();
  if (await discovered.count()) {
    await discovered.selectOption({ label: "Organization energy" });
    const revision = page.getByLabel("Revision", { exact: true });
    if (await revision.evaluate((element) => element.tagName) === "SELECT") {
      await revision.selectOption(seed.org_energy);
    } else {
      await revision.fill(seed.org_energy);
    }
  } else {
    await page.getByLabel("Report definition").fill(seed.energy_report);
    await page.getByLabel(/Rollup revision/).fill(seed.org_energy);
  }
  await page.getByRole("button", { name: "Run report" }).click();
  const download = page.getByRole("button", { name: /Download CSV/ });
  await expect(download).toBeVisible({ timeout: 30_000 });
  const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
  const path = await file.path();
  const { readFileSync } = await import("node:fs");
  const body = readFileSync(path, "utf8");
  expect(body.length).toBeGreaterThan(0);
  expect(body).toMatch(/\d/);
  if (await discovered.count()) await expect(page.getByRole("listitem").filter({ hasText: "Organization energy" }).first()).toBeVisible();
  await shot(page, info.project.name, "report-succeeded");
});

test("signing out clears the session and protected pages redirect to login", async ({ page }) => {
  await signIn(page, users.analyst);
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: /sign out/i }).click();
  await page.waitForURL(/\/login/);
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter((key) => key.startsWith("ums.")))).toEqual([]);
  await page.goto("/dashboards/electricity");
  await expect(page).toHaveURL(/\/login/);
});
