import { test, expect } from "@playwright/test";

test("runtime review approval shows bounded setting and evidence without activation", async ({page}) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {calls.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?runtime-cards");
  const approval = page.locator(".atrm-approval");
  await expect(approval).toContainText("Requested: 2 steps · Effective: 2 steps");
  await expect(approval).toContainText("Recorded baseline: 20 steps · Host ceiling: 20 steps");
  await expect(approval).toContainText("Baseline contracts — pass: 9");
  await expect(approval).toContainText("Proposed contracts — pass: 9");
  await expect(approval).toContainText("does not activate or resume work");
  await expect(page.getByRole("button", {name: "Always this session"})).toHaveCount(0);
  await page.getByRole("button", {name: "Approve", exact: true}).click();
  await expect(page).toHaveTitle("Approved runtime review");
  await expect(page.getByText("Approved review recorded — no activation performed.", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Open direct Runtime controls"}).click();
  await expect(page).toHaveTitle("Opened operations");
  expect(calls).toHaveLength(0);
  await page.screenshot({path: "/tmp/atrm-runtime-chat.png", fullPage: true});
});

test("runtime safety controls stay direct and activation uses the selected saved review", async ({page}) => {
  const calls: any[] = [];
  let paused = false;
  const review = {candidate_id: "internal-candidate", review_id: "internal-review", comparison_id: "internal-comparison", compatible: true, approved: true, eligible_for_review: true, requested_max_steps: 2, effective_max_steps: 2, baseline_max_steps: 20, host_max_steps: 20, baseline_counts: {pass: 9}, proposed_counts: {pass: 9}};
  await page.route("**/api/**", async route => {
    expect(route.request().url()).toContain("/api/workspace/operations");
    const body = route.request().postDataJSON(); calls.push(body);
    if (body.action === "pause") paused = true;
    await route.fulfill({json: body.action === "status" ? {operations: {paused, effective_max_steps: 20, compatibility: "supported"}, findings: [], reviews: [review]} : {paused}});
  });
  await page.goto("/tests/harness.html?runtime");
  for (const name of ["Pause new work", "Resume work", "Restore profile"]) await expect(page.getByRole("button", {name, exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Review runtime in chat"}).click();
  await expect(page).toHaveTitle("Chat runtime-review");
  expect(calls.every(c => c.action === "status")).toBe(true);
  await page.getByRole("button", {name: "Pause new work", exact: true}).click();
  await page.locator("form").getByRole("button", {name: "Pause new work", exact: true}).click();
  await expect(page.getByText("New work is paused", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Review activation", exact: true}).click();
  await expect(page.getByLabel("Receipt or action ID")).toHaveCount(0);
  await expect(page.getByLabel("Review ID", {exact: true})).toHaveCount(0);
  page.on("dialog", dialog => dialog.accept());
  await page.locator("form").getByRole("button", {name: "Activate profile", exact: true}).click();
  await expect.poll(() => calls.filter(c => c.action === "activate").length).toBe(1);
  expect(calls.find(c => c.action === "activate")).toEqual({action: "activate", id: "internal-candidate", review: "internal-review"});
  expect(calls.some(c => ["resume", "rollback", "eval", "evaluate"].includes(c.action))).toBe(false);
  await page.screenshot({path: "/tmp/atrm-runtime-direct.png", fullPage: true});
});
