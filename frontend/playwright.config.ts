import { existsSync } from "node:fs";
import { defineConfig, devices } from "@playwright/test";

// Playwright does not read .env files; Node 22 can.
if (existsSync(".env.local")) process.loadEnvFile(".env.local");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:3001",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "setup", testMatch: /global\.setup\.ts/ },
    { name: "chromium", use: { ...devices["Desktop Chrome"] }, dependencies: ["setup"] },
  ],
  webServer: {
    command: "pnpm dev",
    url: "http://localhost:3001/sign-in",
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
