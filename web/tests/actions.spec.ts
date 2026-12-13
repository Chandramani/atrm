import { test, expect } from "@playwright/test";

test("chat approval shows complete effect, no blanket approval, and uncertain outcome", async ({page}) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {calls.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?action-cards");
  await expect(page.getByRole("heading", {name: "Create Drive file", exact: true})).toBeVisible();
  await expect(page.locator("pre").filter({hasText: /^Authored line 1\n/})).toContainText("Authored line 24");
  await expect(page.getByText("My Drive root (connected account)", {exact: false})).toBeVisible();
  await expect(page.getByRole("button", {name: "Always this session"})).toHaveCount(0);
  await expect(page.getByText("Outcome unknown — no retry authorized", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Open action approvals and revocation controls"}).click();
  await expect(page).toHaveTitle("Opened grants");
  await page.screenshot({path: "/tmp/atrm-action-approval.png", fullPage: true});
  await page.getByRole("button", {name: "Approve", exact: true}).click();
  await expect(page).toHaveTitle("Approved exact effect");
  expect(calls).toHaveLength(0);
});

test("direct grant controls bind selected action/version without asking for IDs or dispatching", async ({page}) => {
  const calls: any[] = [];
  const record = {id: "internal-action", operation: "calendar_cancel", payload: {calendar_id: "primary", event_id: "authored-event", etag: "authored-etag", send_updates: "all"}, state: "prepared", grant: {version: 4, decision: "requested"}};
  await page.route("**/api/**", async route => {
    expect(route.request().url()).toContain("/api/workspace/grants");
    const body = route.request().postDataJSON(); calls.push(body);
    await route.fulfill({json: body.action === "status" ? {actions: [record]} : {decision: "approved"}});
  });
  await page.goto("/tests/harness.html?grants");
  await expect(page.getByText("Attendee notification request: all", {exact: true})).toBeVisible();
  await expect(page.getByText("This cancels the selected event.", {exact: false})).toBeVisible();
  await page.getByRole("button", {name: "Approve exact action", exact: true}).click();
  await expect(page.getByRole("textbox", {name: "ID", exact: true})).toHaveCount(0);
  await expect(page.getByRole("spinbutton", {name: "Exact version"})).toHaveCount(0);
  page.on("dialog", dialog => dialog.accept());
  await page.locator("form").getByRole("button", {name: "Approve exact action", exact: true}).click();
  await expect.poll(() => calls.filter(x => x.action === "approve").length).toBe(1);
  expect(calls.find(x => x.action === "approve")).toEqual({action: "approve", id: "internal-action", version: 4});
  expect(calls.every(x => ["status", "approve"].includes(x.action))).toBe(true);
  await page.getByRole("button", {name: "Prepare an action in chat"}).click();
  await expect(page).toHaveTitle("Chat google-actions");
});
