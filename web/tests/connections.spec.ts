import { test, expect } from "@playwright/test";

test("guidance distinguishes minimum needs from unverified broader settings", async ({page}) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {calls.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?connection-cards");
  await expect(page.getByText("Local guidance · access unverified", {exact: true})).toBeVisible();
  await expect(page.getByText("Minimum service selection for this request: gmail. Writes: None.", {exact: true})).toBeVisible();
  await expect(page.getByText("Currently configured reads: gmail, calendar, drive.", {exact: false})).toBeVisible();
  await expect(page.getByText("No live access check, sign-in or permission change was performed.", {exact: true})).toBeVisible();
  await expect(page.getByRole("button", {name: /sign in|test connection|approve/i})).toHaveCount(0);
  await page.getByRole("button", {name: "Open Connections to review access"}).click();
  await expect(page).toHaveTitle("Opened connections");
  expect(calls).toHaveLength(0);
  await page.screenshot({path: "/tmp/atrm-connection-guidance.png", fullPage: true});
});

test("chat entry makes no auth/probe call and direct controls remain", async ({page}) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {calls.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?connections");
  await expect(page.getByRole("button", {name: "Sign in with Google", exact: true})).toBeVisible();
  await expect(page.getByRole("heading", {name: "MCP servers"})).toBeVisible();
  await page.getByRole("button", {name: "Discuss connection needs in chat"}).click();
  await expect(page).toHaveTitle("Chat connection-guide");
  expect(calls).toHaveLength(0);
});
