import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { shot, signIn, users } from "./fixtures";

// Real-backend access scenarios (isolated seed, see README). The seed grants the
// organization-wide analyst configuration.view_electricalnode and gives Factory A a declared
// topology; the site operator deliberately lacks that grant.

// Activation links, tokens and passwords must stay out of recorded traces.
test.use({ trace: "off", screenshot: "off", video: "off" });
test.beforeEach(({}, info) => { test.skip(info.project.name !== "desktop", "Access scenarios write once and run on desktop."); });

async function selectSite(page: Page, name: string) {
  await page.getByRole("button", { name: "Select workspace" }).first().click();
  await page.getByRole("textbox", { name: "Filter sites and locations" }).fill(name);
  const tree = page.getByRole("tree", { name: "Location hierarchy" });
  await tree.getByRole("button", { name: new RegExp(`^${name}`) }).click();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText(name);
}

test("utilities link to the dashboards the service maps for each utility", async ({ page }, info) => {
  await signIn(page, users.analyst);
  await page.goto("/utilities");
  const link = page.getByRole("link", { name: /^Open / }).first();
  await expect(link).toBeVisible();
  await expect(page.getByText("Dashboards unavailable")).toHaveCount(0);
  const target = await link.getAttribute("href");
  expect(target).toMatch(/^\/dashboards\//);
  await shot(page, info.project.name, "utilities-mapping");
  await link.click();
  await page.waitForURL((url) => url.pathname === target);
});

test("the configured site topology is drawn for an authorized analyst and refused to the operator", async ({ page, browser }, info) => {
  await signIn(page, users.analyst);
  await selectSite(page, "Factory A");
  await page.goto("/electrical");
  const diagram = page.getByRole("group", { name: "Electrical distribution diagram" });
  await expect(diagram).toBeVisible();
  for (const name of ["Utility grid", "Gas genset", "Main distribution board", "Plant load"]) {
    await expect(diagram.getByRole("button", { name: new RegExp(`^${name},`) })).toBeVisible();
  }
  // The analyst may see the topology but not the genset's BMS reading: stated, not invented.
  await expect(diagram.getByText("Not authorized")).toBeVisible();
  await shot(page, info.project.name, "electrical-topology");

  const operator = await (await browser.newContext()).newPage();
  try {
    await signIn(operator, users.operator);
    await operator.goto("/electrical");
    const denied = operator.getByRole("main").getByRole("alert");
    await expect(denied).toContainText("Access denied");
    await expect(denied).toContainText("not authorized to view the electrical topology");
    await expect(operator.getByRole("group", { name: "Electrical distribution diagram" })).toHaveCount(0);
  } finally {
    await operator.close();
  }
});

test("adding a widget offers only measurements the service reports as readable", async ({ page }) => {
  // UI-09 authorizes through the BMS telemetry feature, like widget data reads. This utility
  // seed has no BMS devices, so the service offers none and the editor must say so rather
  // than list unreadable meters. The positive case needs a BACnet device (Track E browser).
  await signIn(page, users.admin);
  await page.goto("/dashboards/electricity");
  await page.getByRole("button", { name: "Edit dashboard" }).click();
  await page.getByRole("button", { name: "Add widget" }).click();
  const dialog = page.getByRole("dialog", { name: "Add widget" });
  await expect(dialog.getByText("Only measurements you are authorized to read are listed.", { exact: false })).toBeVisible();
  await expect(dialog.getByText("You cannot read any device measurements in this organization.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Add" })).toBeDisabled();
  await dialog.getByLabel("Find a measurement").fill("genset");
  await expect(dialog.getByText("No readable measurement matches this search.")).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Close editor" }).click();
});

test.describe("permission revocation during an active session", () => {
  test("an activated member loses access on the next request after revocation", async ({ page, browser }) => {
    await signIn(page, users.admin);
    await page.goto("/admin");
    await page.getByRole("tab", { name: "Invitations" }).click();
    await page.getByRole("button", { name: "Invite user" }).click();
    const email = `ui-revoke-${randomUUID()}@scenario-utility.test`;
    await page.getByLabel("Email", { exact: true }).fill(email);
    await page.getByLabel("Role", { exact: true }).selectOption({ label: "Energy analyst" });
    await page.getByRole("button", { name: "Create invitation" }).click();
    const link = await page.getByLabel("Activation link").inputValue();
    await page.getByRole("button", { name: "Done" }).click();

    const member = await (await browser.newContext({ baseURL: new URL(page.url()).origin })).newPage();
    try {
      await member.goto(`/activate${new URL(link).hash}`);
      const secret = randomUUID();
      await member.getByLabel("New password").fill(secret);
      await member.getByLabel("Confirm password").fill(secret);
      await member.getByRole("button", { name: "Accept invitation" }).click();
      await expect(member.getByRole("status")).toContainText("Invitation accepted");
      await member.getByRole("link", { name: "Sign in" }).click();
      await member.getByLabel("Email", { exact: true }).fill(email);
      await member.getByLabel("Password", { exact: true }).fill(secret);
      await member.getByRole("button", { name: "Sign in" }).click();
      await expect(member.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Scenario B");
      await member.goto("/utilities");
      await expect(member.getByRole("link", { name: /^Open / }).first()).toBeVisible();

      // The administrator ends the grant while the member's session stays open.
      await page.getByRole("tab", { name: "Members" }).click();
      await page.getByLabel("Search members by email").fill(email);
      const row = page.getByRole("row").filter({ hasText: email });
      await row.getByRole("button", { name: "Revoke" }).click();
      await page.getByRole("dialog", { name: "Revoke access" }).getByRole("button", { name: "Revoke access" }).click();
      await expect(row).toContainText("Not current");

      // Same session, no new sign-in: the next request is authorized against current grants.
      await member.goto("/utilities");
      await expect(member.getByRole("link", { name: /^Open / })).toHaveCount(0);
      await member.goto("/");
      await expect(member.getByText(/No accessible organizations|do not have permission|No dashboards in this scope/).first()).toBeVisible();
    } finally {
      await member.close();
    }
  });
});
