import { expect, test } from "@playwright/test";
import { seed, shot, signIn, users } from "./fixtures";

// UI-08 and UI-11 against the isolated backend with DISCOVERY_API_ENABLED=true. The seeded
// operator role has no organizations.view_site or view_location: its workspace must come
// from auth/me/workspaces/, and search returns only what its grants allow.

test.beforeEach(({}, info) => { test.skip(info.project.name !== "desktop", "Discovery is exercised once, on desktop."); });

test("operator without site-view sees only its granted site in the workspace tree", async ({ page }, info) => {
  await signIn(page, users.operator);
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Factory A");
  await page.getByRole("button", { name: "Select workspace" }).first().click();
  const tree = page.getByRole("tree", { name: "Location hierarchy" });
  await expect(tree.getByText("Factory A")).toBeVisible();
  await expect(tree.getByText("Factory B")).toHaveCount(0);
  await shot(page, info.project.name, "workspace-operator-discovery");
});

test("global search finds authorized equipment and opens it in its site", async ({ page }, info) => {
  await signIn(page, users.analyst);
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Search" });
  await dialog.getByRole("combobox").fill("genset");
  const hit = dialog.getByRole("option").filter({ hasText: "Gas genset (Metered plant)" });
  await expect(hit).toBeVisible();
  await expect(hit).toContainText("Equipment");
  await shot(page, info.project.name, "search-results");
  await hit.click();
  await page.waitForURL((url) => url.pathname === `/equipment/${seed.genset_asset}`);
  await expect(page.getByRole("heading", { name: "Power generation" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Factory A");
});

test("global search reports nothing for resources outside the caller's grants", async ({ page }) => {
  await signIn(page, users.operator);
  await page.keyboard.press("Control+k");
  const dialog = page.getByRole("dialog", { name: "Search" });
  await dialog.getByRole("combobox").fill("Factory B");
  await expect(dialog.getByText("No authorized page or resource matches.")).toBeVisible();
});
