import { createPublicKey, generateKeyPairSync, randomUUID, verify } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

// Licensing workflow over the production-mode console (LIC-A05..A07). serve.py prepare provides the
// synthetic operators, a disposable signing key and trust root, and two fresh installations whose
// first trust snapshot activates that key. No customer equipment or production key is involved.
const state = process.env.VENDOR_CONSOLE_STATE ?? "";
const origin = process.env.VENDOR_CONSOLE_URL ?? "https://127.0.0.1:18444";
const password = JSON.parse(readFileSync(join(state, "env.json"), "utf8")).password as string;
type Installation = { pk: number; label: string; installation_id: string; tenant_id: string };
const fixture = JSON.parse(readFileSync(join(state, "fixture.json"), "utf8")) as {
  customer: string;
  installations: { offline: Installation; online: Installation };
  signing_key_id: string;
  signing_public_key: string;
};
const PROTOCOLS = ["bms.edge", "edge.modbus", "edge.snmp", "edge.snmp.events", "edge.mqtt"];
const planName = `Edge protocols ${randomUUID().slice(0, 8)}`;

test.describe.configure({ mode: "serial" });

async function signIn(page: Page, username: string) {
  await page.goto("/console/login/");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("navigation", { name: "Console" })).toBeVisible();
}

function request(installation: Installation, operation: "activate" | "renew", last: number | null) {
  return JSON.stringify({
    version: 1, operation, last_sequence: last,
    installation_id: installation.installation_id, tenant_id: installation.tenant_id,
  });
}

function expiry(days: number) {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 16);
}

async function issue(page: Page, raw: string, days: number) {
  await page.goto("/console/activate/");
  await page.getByLabel("Activation request").fill(raw);
  await page.getByRole("combobox", { name: /^Plan/ }).selectOption({ label: planName });
  await page.getByLabel("Expires at (UTC)").fill(expiry(days));
  await page.getByRole("button", { name: "Issue signed response" }).click();
  await expect(page).toHaveURL(/\/console\/licenses\/\d+\/$/);
}

// A same-origin POST that carries the real CSRF token, so a refusal can only be the permission check.
async function postWithCsrf(page: Page, path: string, form: Record<string, string>) {
  const csrf = (await page.context().cookies()).find((cookie) => cookie.name === "csrftoken")?.value ?? "";
  return page.request.post(path, { form, headers: { "X-CSRFToken": csrf, Referer: `${origin}/console/` } });
}

test("signer selects the installation, configures protocol entitlements, signs, exports and renews", async ({ page }) => {
  const installation = fixture.installations.offline;
  await signIn(page, "console-signer");
  // Customer and installation selection.
  await page.goto("/console/customers/");
  await page.getByLabel("Search customers").fill(fixture.customer);
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByRole("link", { name: fixture.customer }).click();
  await page.getByRole("link", { name: installation.label }).click();
  await expect(page.getByText(installation.installation_id)).toBeVisible();
  // Plan selection with protocol entitlements.
  await page.goto("/console/plans/new/");
  await page.getByLabel("Name").fill(planName);
  for (const box of await page.locator('input[name="modules"]').all()) await box.check();
  for (const code of PROTOCOLS) {
    await page.getByRole("checkbox", { name: new RegExp(`^${code.replace(/\./g, "\\.")} —`) }).check();
  }
  await page.getByLabel("Device capacity").fill("50");
  await page.getByLabel("Collector capacity").fill("2");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/console\/plans\/$/);
  await expect(page.getByText(planName)).toBeVisible();
  // Offline activation: signed with the disposable key.
  await issue(page, request(installation, "activate", null), 30);
  await expect(page.getByRole("heading", { name: /License sequence 1/ })).toBeVisible();
  // Export: the downloaded response verifies against the registered public key.
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Download signed response" }).click(),
  ]);
  const exported = JSON.parse(readFileSync((await download.path()) ?? "", "utf8"));
  const payload = Buffer.from(exported.payload, "base64");
  const key = createPublicKey({
    key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(fixture.signing_public_key, "base64")]),
    format: "der", type: "spki",
  });
  expect(verify(null, payload, key, Buffer.from(exported.signature, "base64"))).toBe(true);
  const document = JSON.parse(payload.toString("utf8"));
  expect(document.installation_id).toBe(installation.installation_id);
  expect(document.tenant_id).toBe(installation.tenant_id);
  expect(document.sequence).toBe(1);
  expect(document.features).toEqual(expect.arrayContaining(PROTOCOLS));
  // Renewal supersedes the first license.
  await issue(page, request(installation, "renew", 1), 60);
  await expect(page.getByRole("heading", { name: /License sequence 2/ })).toBeVisible();
  // A replayed stale renewal is refused with the sequence conflict, not silently issued.
  await page.goto("/console/activate/");
  await page.getByLabel("Activation request").fill(request(installation, "renew", 1));
  await page.getByRole("combobox", { name: /^Plan/ }).selectOption({ label: planName });
  await page.getByLabel("Expires at (UTC)").fill(expiry(60));
  await page.getByRole("button", { name: "Issue signed response" }).click();
  await expect(page.getByRole("alert")).toContainText("sequence does not match");
  await page.goto(`/console/installations/${installation.pk}/`);
  const history = page.getByRole("table").first();
  await expect(history.getByRole("row").filter({ hasText: "SUPERSEDED" })).toHaveCount(1);
  await expect(history.getByRole("row").filter({ hasText: "CURRENT" })).toHaveCount(1);
});

test("signer revokes and reinstates the current license through signed trust snapshots", async ({ page }) => {
  const installation = fixture.installations.offline;
  await signIn(page, "console-signer");
  await page.goto(`/console/installations/${installation.pk}/`);
  await page.getByRole("link", { name: "2", exact: true }).click();
  await expect(page.getByTestId("trust-state")).toContainText("No revocation");
  await page.getByLabel("Reason").fill("Synthetic contract suspension");
  await page.getByRole("button", { name: "Revoke license" }).click();
  await expect(page.getByTestId("trust-state")).toHaveText("REVOKED");
  await expect(page.getByText(/Trust snapshot \d+ published: license revoked/)).toBeVisible();
  await page.getByLabel("Reason").fill("Synthetic contract restored");
  await page.getByRole("button", { name: "Reinstate license" }).click();
  await expect(page.getByTestId("trust-state")).toHaveText("REINSTATED");
  await expect(page.getByRole("button", { name: "Revoke license" })).toBeVisible();
});

test("online requests are reviewed: one rejected with a reason, one approved and issued", async ({ page }) => {
  const installation = fixture.installations.online;
  await signIn(page, "console-signer");
  await page.goto(`/console/installations/${installation.pk}/`);
  await page.getByRole("button", { name: "Create installation credential" }).click();
  const token = ((await page.locator("#token").textContent()) ?? "").trim();
  expect(token.length).toBeGreaterThan(30);
  const submit = (requestId: string) =>
    page.request.post(`${origin}/api/v1/installation/activation-requests/`, {
      data: { activation_request: request(installation, "activate", null), request_id: requestId },
      headers: { Authorization: `Installation ${token}` },
    });
  const unauthenticated = await page.request.post(`${origin}/api/v1/installation/activation-requests/`, {
    data: { activation_request: request(installation, "activate", null), request_id: randomUUID() },
  });
  expect(unauthenticated.status()).toBe(401);
  const review = async (decision: "Approve and issue" | "Reject") => {
    await page.goto("/console/online/?status=PENDING");
    await page.getByRole("row").filter({ hasText: installation.label }).getByRole("link", { name: "Review" }).click();
    await page.getByLabel("Decision").selectOption({ label: decision });
    if (decision === "Reject") {
      await page.getByLabel("Reason").fill("Synthetic rejection: purchase order missing");
    } else {
      await page.getByRole("combobox", { name: /^Plan/ }).selectOption({ label: planName });
      await page.getByLabel("Expires at (UTC)").fill(expiry(30));
    }
    await page.getByRole("button", { name: "Submit decision" }).click();
    await expect(page).toHaveURL(/\/console\/online\/$/);
  };
  expect((await submit(randomUUID())).status()).toBe(202);
  await review("Reject");
  await page.goto("/console/online/?status=REJECTED");
  await expect(page.getByRole("row").filter({ hasText: installation.label })).toHaveCount(1);
  expect((await submit(randomUUID())).status()).toBe(202);
  await review("Approve and issue");
  await page.goto("/console/online/?status=ISSUED");
  await expect(page.getByRole("row").filter({ hasText: installation.label })).toHaveCount(1);
  await page.goto(`/console/installations/${installation.pk}/`);
  await expect(page.getByRole("table").first().getByRole("row").filter({ hasText: "CURRENT" })).toHaveCount(1);
});

test("signing keys: the signer registers a public key; an operator without the grant cannot", async ({ page }) => {
  await signIn(page, "console-signer");
  await page.goto("/console/keys/");
  await expect(page.getByText(fixture.signing_key_id).first()).toBeVisible();
  await expect(page.getByText("Registered", { exact: true })).toBeVisible();
  const rotation = `qual-rotation-${randomUUID().slice(0, 8)}`;
  // A disposable public key only; its private half is discarded.
  const spki = generateKeyPairSync("ed25519").publicKey.export({ format: "der", type: "spki" });
  await page.getByLabel("Key id").fill(rotation);
  await page.getByLabel("Public key").fill(Buffer.from(spki.subarray(12)).toString("base64"));
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByRole("row").filter({ hasText: rotation })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();

  await signIn(page, "console-operator");
  await page.goto("/console/keys/");
  await expect(page.getByRole("button", { name: "Register" })).toHaveCount(0);
  const forced = await postWithCsrf(page, "/console/keys/", { key_id: "forced-key", public_key: "AAAA" });
  expect(forced.status()).toBe(403);
  expect((await page.goto("/console/activate/"))?.status()).toBe(403);
});

test("a viewer is refused every licensing operation even with a valid CSRF token", async ({ page }) => {
  await signIn(page, "console-viewer");
  for (const path of ["/console/activate/", "/console/online/", "/console/plans/new/", "/console/keys/", "/console/licenses/"]) {
    expect((await page.goto(path))?.status(), path).toBe(403);
  }
  await page.goto("/console/customers/");
  const refused = [
    await postWithCsrf(page, "/console/licenses/1/trust/", { action: "revoke", reason: "forced" }),
    await postWithCsrf(page, "/console/activate/", { activation_request: "{}", request_id: randomUUID() }),
    await postWithCsrf(page, `/console/installations/${fixture.installations.online.pk}/credentials/`, {}),
  ];
  expect(refused.map((response) => response.status())).toEqual([403, 403, 403]);
});

test("audit history records signing, export, review, trust and key changes", async ({ page }) => {
  await signIn(page, "console-signer");
  for (const action of ["license.exported", "online_request.rejected", "TRUST_PUBLISHED", "signing_key.registered", "installation_credential.created"]) {
    await page.goto(`/console/audit/?action=${encodeURIComponent(action)}`);
    await expect(page.getByRole("row").filter({ hasText: action }).first(), action).toBeVisible();
  }
  const trust = page.getByRole("row").filter({ hasText: "TRUST_PUBLISHED" });
  await page.goto(`/console/audit/?action=TRUST_PUBLISHED&target=${fixture.installations.offline.installation_id}`);
  // Activation snapshot from prepare, then revoke and reinstate from the browser.
  await expect(trust).toHaveCount(3);
});
