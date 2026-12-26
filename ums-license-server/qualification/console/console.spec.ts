import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

// Synthetic operators from serve.py prepare; the password never leaves the state directory.
const origin = process.env.VENDOR_CONSOLE_URL ?? "https://127.0.0.1:18444";
const password = JSON.parse(readFileSync(join(process.env.VENDOR_CONSOLE_STATE ?? "", "env.json"), "utf8")).password as string;

async function signIn(page: Page, username: string, secret = password) {
  await page.goto("/console/login/");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(secret);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("a protected page redirects to sign-in and a wrong password is refused", async ({ page }) => {
  await page.goto("/console/customers/");
  await expect(page).toHaveURL(/\/console\/login\/\?next=/);
  await signIn(page, "console-operator", `${password}x`);
  await expect(page.getByRole("alert")).toHaveText("The username or password is incorrect.");
});

test("session and CSRF cookies are Secure and the session is HttpOnly", async ({ page, context }) => {
  await signIn(page, "console-operator");
  await expect(page.getByRole("navigation", { name: "Console" })).toBeVisible();
  const cookies = Object.fromEntries((await context.cookies()).map((c) => [c.name, c]));
  expect(cookies.sessionid.secure).toBe(true);
  expect(cookies.sessionid.httpOnly).toBe(true);
  expect(cookies.csrftoken.secure).toBe(true);
  expect(await page.evaluate(() => document.cookie)).not.toContain("sessionid");
});

test("operator creates and finds a customer, and the change is audited", async ({ page }) => {
  await signIn(page, "console-operator");
  const name = `Synthetic customer ${randomUUID().slice(0, 8)}`;
  await page.getByRole("navigation", { name: "Console" }).getByRole("link", { name: "Customers" }).click();
  await page.getByRole("link", { name: "New customer" }).click();
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Contact email").fill("contact@synthetic-customer.test");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.goto("/console/customers/");
  await page.getByLabel("Search customers").fill(name);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByRole("link", { name })).toBeVisible();
  await page.goto("/console/audit/?action=customer.");
  await expect(page.getByRole("row").filter({ hasText: "customer.created" }).filter({ hasText: name }).first()).toBeVisible();
});

test("operator API credential is shown once, then revoked", async ({ page }) => {
  await signIn(page, "console-operator");
  const name = `qual-${randomUUID().slice(0, 8)}`;
  await page.goto("/console/credentials/");
  await page.getByLabel("Name").fill(name);
  await page.getByRole("button", { name: "Create credential for me" }).click();
  await expect(page.getByRole("heading", { name: "Credential created" })).toBeVisible();
  const token = (await page.locator("#token").textContent()) ?? "";
  expect(token.length).toBeGreaterThan(30);
  await page.goto("/console/credentials/");
  expect(await page.content()).not.toContain(token);
  const row = page.getByRole("row").filter({ hasText: name });
  await row.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByRole("row").filter({ hasText: name })).toContainText("Revoked");
});

test("operator without signing grants sees no signing actions and is refused when forcing them", async ({ page }) => {
  await signIn(page, "console-operator");
  const nav = page.getByRole("navigation", { name: "Console" });
  await expect(nav.getByRole("link", { name: "Activate / renew" })).toHaveCount(0);
  const response = await page.goto("/console/activate/");
  expect(response?.status()).toBe(403);
});

test("a viewer sees only the navigation it is granted and is refused writes", async ({ page }) => {
  await signIn(page, "console-viewer");
  const nav = page.getByRole("navigation", { name: "Console" });
  await expect(nav.getByRole("link")).toHaveText(["Overview", "Customers"]);
  await nav.getByRole("link", { name: "Customers" }).click();
  await expect(page.getByRole("link", { name: "New customer" })).toHaveCount(0);
  for (const path of ["/console/audit/", "/console/customers/new/", "/console/credentials/", "/console/licenses/"]) {
    expect((await page.goto(path))?.status(), path).toBe(403);
  }
});

test("a POST without the CSRF token is refused even for an operator allowed to write", async ({ page }) => {
  await signIn(page, "console-operator");
  const name = `forged-${randomUUID().slice(0, 8)}`;
  const forged = await page.request.post("/console/customers/new/", {
    form: { name, contact_email: "forged@synthetic-customer.test" },
    headers: { Referer: `${origin}/console/` },
  });
  expect(forged.status()).toBe(403);
  expect(await forged.text()).toContain("CSRF verification failed");
  await page.goto(`/console/customers/?q=${name}`);
  await expect(page.getByText("No customers.")).toBeVisible();
});

test("sign-out ends the session", async ({ page }) => {
  await signIn(page, "console-operator");
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.goto("/console/customers/");
  await expect(page).toHaveURL(/\/console\/login\//);
});

test("Django admin refuses a console operator without staff status", async ({ page }) => {
  await signIn(page, "console-operator");
  await page.goto("/admin/");
  await expect(page).toHaveURL(/\/admin\/login\//);
});
