import { readFileSync } from "node:fs";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";

// Accepts only the disposable leaf key (SPKI pin); the chain is verified against the CA separately.
const pin = readFileSync(join(process.env.VENDOR_CONSOLE_STATE ?? "", "spki.txt"), "utf8").trim();
export default defineConfig({
  testDir: __dirname,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.VENDOR_CONSOLE_URL ?? "https://127.0.0.1:18444",
    trace: "off", screenshot: "off", video: "off",
    launchOptions: { args: [`--ignore-certificate-errors-spki-list=${pin}`] },
  },
  projects: [{ name: "desktop", use: { ...devices["Desktop Chrome"] } }],
});
