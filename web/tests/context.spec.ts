import { test, expect } from "@playwright/test";

test("direct memory inspection and correction retain exact targets without ID entry", async ({ page }) => {
  let items: any[] = [{id: "internal-memory", text: "Morning meetings", key: "schedule", kind: "fact", origin: "user", generation: 1}];
  const original = items[0]; const calls: any[] = [];
  await page.route("**/api/**", async route => {
    const body = route.request().postDataJSON(); calls.push(body);
    if (body.action === "correct") { expect(body.expected_memory).toEqual(original); items = [{...original, text: body.text, generation: 2}]; }
    if (body.action === "forget") { expect(body.expected_memory.generation).toBe(2); items = []; }
    await route.fulfill({ json: {items, kinds: ["fact", "procedure", "episode"]} });
  });
  await page.goto("/tests/harness.html?context=memory");
  await page.getByRole("button", {name: "Correct memory", exact: true}).click();
  await expect(page.getByLabel("Receipt or action ID")).toHaveCount(0);
  await page.getByLabel("Corrected text").fill("Afternoon meetings");
  await page.locator("form").getByRole("button", {name: "Correct memory", exact: true}).click();
  await expect(page.locator("article").getByRole("heading", {name: "Afternoon meetings"})).toBeVisible();
  page.on("dialog", dialog => dialog.accept());
  await page.getByRole("button", {name: "Forget memory", exact: true}).click();
  await page.locator("form").getByRole("button", {name: "Forget memory", exact: true}).click();
  await expect(page.getByRole("heading", {name: "A clean slate"})).toBeVisible();
  await page.getByRole("button", {name: "Review memory in chat"}).click();
  await expect(page).toHaveTitle("Chat memory");
  expect(calls.every(c => ["status", "correct", "forget"].includes(c.action))).toBeTruthy();
});

test("recovery release is a direct inspected action, not a chat retry", async ({ page }) => {
  let unresolved = true; const calls: any[] = [];
  await page.route("**/api/**", async route => {
    const body = route.request().postDataJSON(); calls.push(body);
    if (body.action === "resolve") { expect(body).toMatchObject({session: "authored", id: "call-1", binding: "binding-1", run: "run-1"}); unresolved = false; return route.fulfill({json: {outcome: "unknown; released for another approved attempt"}}); }
    return route.fulfill({json: {calls: unresolved ? [{session: "authored", tool: "authored_send", call_id: "call-1", binding: "binding-1", run: "run-1", payload_status: "unavailable"}] : [], budgets: [], children: []}});
  });
  await page.goto("/tests/harness.html?context=recovery");
  await expect(page.getByText("Original arguments are unavailable", {exact: false})).toBeVisible();
  await page.getByRole("button", {name: "Inspect release"}).click();
  await expect(page.getByLabel("Exact binding hash")).toHaveCount(0);
  page.on("dialog", dialog => dialog.accept());
  await page.locator("form").getByRole("button", {name: "Release interrupted call"}).click();
  await expect(page.getByText("unknown; released for another approved attempt")).toBeVisible();
  expect(calls.some(c => c.action === "retry-child")).toBeFalsy();
  await page.screenshot({path: "/tmp/atrm-recovery-direct.png", fullPage: true});
});

test("chat memory approval and recovery guidance expose safety controls", async ({page}) => {
  await page.route("**/api/**", route => route.abort());
  await page.goto("/tests/harness.html?context-cards");
  await expect(page.getByRole("button", {name: "Always this session"})).toHaveCount(0);
  await expect(page.getByText("Outcome remains unknown.", {exact: false})).toBeVisible();
  await page.getByRole("button", {name: "Open direct recovery controls"}).click();
  await expect(page).toHaveTitle("Opened recovery");
  await page.screenshot({path: "/tmp/atrm-context-chat-cards.png", fullPage: true});
});
