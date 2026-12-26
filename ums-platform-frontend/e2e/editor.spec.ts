import { expect, test, type Page } from "@playwright/test";
import { shot, signIn, users } from "./fixtures";

// The editor writes real revisions through the workspace revision API, so this file
// runs once (desktop) and restores the original label before finishing.
test.describe.configure({ mode: "serial" });
test.beforeEach(({}, info) => test.skip(info.project.name !== "desktop", "Editor revisions are qualified once."));

const ORIGINAL = "Genset energy";
const RENAMED = "Genset energy (UI-04)";

async function openEditor(page: Page) {
  await page.goto("/dashboards/electricity");
  await page.getByRole("button", { name: "Edit dashboard" }).click();
  await expect(page.getByText("Editing")).toBeVisible();
}

async function rename(page: Page, from: string, to: string) {
  await page.getByRole("button", { name: `Configure ${from}` }).click();
  await page.getByLabel("Label").fill(to);
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByText("Unsaved changes")).toBeVisible();
}

test("platform administrator saves a draft, publishes it and sees it live", async ({ page }, info) => {
  await signIn(page, users.admin);
  await openEditor(page);
  await shot(page, info.project.name, "editor");
  await rename(page, ORIGINAL, RENAMED);
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("status")).toContainText(/draft/i);
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByRole("status")).toContainText(/publish/i);
  await page.getByRole("button", { name: "Close editor" }).click();
  await page.reload();
  await expect(page.getByText(RENAMED).first()).toBeVisible();
});

test("a stale working copy is refused with a conflict and nothing is overwritten", async ({ browser }) => {
  const first = await (await browser.newContext()).newPage();
  const second = await (await browser.newContext()).newPage();
  await signIn(first, users.admin);
  await signIn(second, users.admin);
  await openEditor(first);
  await openEditor(second);
  await rename(first, RENAMED, "Genset energy (first)");
  await first.getByRole("button", { name: "Save draft" }).click();
  await expect(first.getByRole("status")).toContainText(/draft/i);
  await rename(second, RENAMED, "Genset energy (second)");
  await second.getByRole("button", { name: "Save draft" }).click();
  await expect(second.getByRole("dialog")).toContainText("changed by someone else");
  await second.getByRole("button", { name: /Load latest/ }).click();
  await expect(second.getByText("Genset energy (first)").first()).toBeVisible();
  // Restore the original published label.
  await rename(second, "Genset energy (first)", ORIGINAL);
  await second.getByRole("button", { name: "Publish" }).click();
  await expect(second.getByRole("status")).toContainText(/publish/i);
  await first.context().close();
  await second.context().close();
});
