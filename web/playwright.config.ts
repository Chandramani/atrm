import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests", testMatch: "*.spec.ts", workers: 1,
  use: { baseURL: "http://127.0.0.1:18765", launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } },
  webServer: { command: "npm run dev -- --host 127.0.0.1 --port 18765 --strictPort", url: "http://127.0.0.1:18765/tests/harness.html", reuseExistingServer: false },
});
