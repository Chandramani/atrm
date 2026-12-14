import { test, expect } from "@playwright/test";

test("routing waits for a choice and sends only the bound selection", async ({page}) => {
  const calls: any[] = [];
  await page.route("**/api/**", async route => {
    expect(route.request().url()).toContain("/api/authored-route-choice");
    calls.push(route.request().postDataJSON());
    await route.fulfill({json: {status: "chosen", skill: "google-actions", tools: ["read_skill", "google_action_plan", "google_action_execute"]}});
  });
  await page.goto("/tests/harness.html?routing");
  await expect(page.getByRole("group", {name: "Choose a workflow"})).toContainText("Nothing has run");
  expect(calls).toHaveLength(0);
  await page.getByRole("button", {name: "google-actions", exact: true}).click();
  await expect(page.getByText("Chosen workflow: google-actions", {exact: true})).toBeVisible();
  expect(calls).toEqual([{request_id: "authored-bound-request", skill: "google-actions"}]);
  await page.getByText("Workflow scope and routing limits", {exact: true}).click();
  await expect(page.getByText("Last selected scope:", {exact: false})).toContainText("google_action_execute");
  await page.screenshot({path: "/tmp/atrm-routing-chosen.png", fullPage: true});
});

test("manual custom/general overrides and automatic mode do not run work themselves", async ({page}) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {calls.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?routing");
  await page.getByLabel("Workflow override").selectOption("expense-audit");
  await expect(page).toHaveTitle("Manual expense-audit");
  await page.getByText("Workflow scope and routing limits", {exact: true}).click();
  await expect(page.getByText("Unrestricted tool catalog; existing approvals still apply.", {exact: true}).last()).toBeVisible();
  await expect(page.getByRole("button", {name: "google-actions", exact: true})).toBeDisabled();
  await page.getByLabel("Workflow override").selectOption("__general__");
  await expect(page).toHaveTitle("Manual general");
  await page.getByLabel("Workflow override").selectOption("");
  await expect(page).toHaveTitle("Automatic");
  await page.getByRole("button", {name: "Toggle running"}).click();
  await expect(page.getByLabel("Workflow override")).toBeDisabled();
  await expect(page.getByRole("button", {name: "connection-guide", exact: true})).toBeDisabled();
  expect(calls).toHaveLength(0);
  await page.setViewportSize({width: 375, height: 800});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path: "/tmp/atrm-routing-mobile.png", fullPage: true});
});
