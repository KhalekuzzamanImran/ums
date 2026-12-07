import { readFileSync } from "node:fs";
import { expect, type Page } from "@playwright/test";

/**
 * UI-04 runs against a real, isolated Common UMS backend seeded with synthetic
 * data (common-ums/scripts/seed_ui_qualification.py). Nothing here is mocked.
 *   UMS_UI_PASSWORD  password of the synthetic users
 *   UMS_UI_SEED      path to the seed output (tenant, organization, references)
 *   UMS_UI_ARTIFACTS directory for screenshots (defaults to ./e2e-artifacts)
 */
export const password = required("UMS_UI_PASSWORD");
export const seed = JSON.parse(readFileSync(required("UMS_UI_SEED"), "utf8")) as Record<string, string>;
export const artifacts = process.env.UMS_UI_ARTIFACTS ?? "e2e-artifacts";
export const users = {
  admin: "ui-admin@scenario-utility.test",
  analyst: "analyst@scenario-utility.test",
  operator: "operator@scenario-utility.test",
} as const;

function required(name: string) {
  const value = process.env[name];
  if (!value) throw new Error(`${name} must be set for UI-04 browser qualification.`);
  return value;
}

export async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((url) => url.pathname === "/");
  // The breadcrumb is visible at every width; the selector sits in the drawer on narrow screens.
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Scenario B");
}

/** Navigation entries live in the sidebar on wide screens and in a drawer on narrow ones. */
export async function navigation(page: Page) {
  const open = page.getByRole("button", { name: "Open navigation" });
  if (await open.isVisible()) await open.click();
  return page.getByRole("navigation", { name: "Primary" }).last();
}

export async function shot(page: Page, project: string, name: string) {
  await page.waitForLoadState("networkidle").catch(() => undefined);
  // Capture settled content: wait (bounded) until loading skeletons are gone.
  await expect(page.locator("main .animate-pulse")).toHaveCount(0, { timeout: 15_000 }).catch(() => undefined);
  await page.screenshot({ path: `${artifacts}/${project}/${name}.png`, fullPage: true });
}
