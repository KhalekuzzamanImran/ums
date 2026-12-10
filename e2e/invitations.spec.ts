import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import { signIn, users } from "./fixtures";

test.use({ trace: "off", screenshot: "off", video: "off" });

test("tenant admin invites a user, resends the link and the user activates and signs in", async ({ page, browser }, info) => {
  test.skip(info.project.name !== "desktop", "The invitation lifecycle mutates the disposable database once.");
  await signIn(page, users.admin);
  await page.goto("/admin");
  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByRole("button", { name: "Invite user" }).click();
  const email = `ui-invite-${randomUUID()}@scenario-utility.test`;
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Role", { exact: true }).selectOption({ label: "Energy analyst" });
  await page.getByRole("button", { name: "Create invitation" }).click();
  const original = await page.getByLabel("Activation link").inputValue();
  await page.getByRole("button", { name: "Done" }).click();
  const row = page.getByRole("row").filter({ hasText: email });
  await expect(row).toContainText(/pending/i);
  await row.getByRole("button", { name: "Resend" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Resend invitation" }).click();
  const replacement = await page.getByLabel("Activation link").inputValue();
  await page.getByRole("button", { name: "Done" }).click();

  const invitee = await browser.newPage({ baseURL: page.url() });
  try {
    // Forward only the fragment to the isolated frontend under test.
    await invitee.goto(`/activate${new URL(original).hash}`);
    await expect(invitee.getByRole("main").getByRole("alert")).toContainText("no longer available");
    await invitee.goto("/");
    await invitee.goto(`/activate${new URL(replacement).hash}`);
    const password = randomUUID();
    await invitee.getByLabel("New password").fill(password);
    await invitee.getByLabel("Confirm password").fill(password);
    await invitee.getByRole("button", { name: "Accept invitation" }).click();
    await expect(invitee.getByRole("status")).toContainText("Invitation accepted");
    await invitee.getByRole("link", { name: "Sign in" }).click();
    await invitee.getByLabel("Email", { exact: true }).fill(email);
    await invitee.getByLabel("Password", { exact: true }).fill(password);
    await invitee.getByRole("button", { name: "Sign in" }).click();
    await expect(invitee.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Scenario B");
    await page.getByRole("button", { name: "Refresh invitations" }).click();
    await expect(row.filter({ hasText: /accepted/i })).toBeVisible();
  } finally {
    await invitee.close();
  }
});
