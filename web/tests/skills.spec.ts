import { test, expect } from "@playwright/test";

test("skill installation approval exposes instructions and tool scope without activating", async ({page}) => {
  const requests: string[] = [];
  await page.route("**/api/**", route => {requests.push(route.request().url()); return route.abort();});
  await page.goto("/tests/harness.html?skill-cards");
  await expect(page.getByText("Proposed instructions", {exact: true})).toBeVisible();
  await expect(page.locator("pre").filter({hasText: /^1\. Read only the requested note/})).toBeVisible();
  await expect(page.getByText("read_file", {exact: true})).toBeVisible();
  await expect(page.getByText("Local · No per-call approval required · Private data", {exact: false})).toBeVisible();
  await expect(page.getByRole("button", {name: "Always this session"})).toHaveCount(0);
  await expect(page.getByText("Choose Use explicitly when ready.", {exact: true})).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await page.getByRole("button", {name: "Open Skills to inspect or explicitly use"}).click();
  await expect(page).toHaveTitle("Opened skills");
  expect(requests).toHaveLength(0);
  await page.screenshot({path: "/tmp/atrm-skill-review.png", fullPage: true});
});

test("direct editing remains available and Use is a separate explicit action", async ({page}) => {
  let skills: any[] = []; const calls: any[] = [];
  await page.route("**/api/**", async route => {
    const request = route.request(); calls.push({url: request.url(), method: request.method()});
    if (request.method() === "POST" && !request.url().endsWith("/refresh")) {
      const body = request.postDataJSON(); expect(body.tools).toEqual(["read_file"]);
      skills = [{...body, builtin: false, replaces_builtin: false}];
    }
    return route.fulfill({json: {skills, waiting_sessions: []}});
  });
  await page.goto("/tests/harness.html?skills");
  await page.getByRole("button", {name: "Draft a skill in chat"}).click();
  await expect(page).toHaveTitle("Chat skill-authoring");
  expect(calls).toHaveLength(0);
  await page.getByRole("button", {name: "New skill"}).click();
  await page.getByLabel("Name", {exact: true}).fill("authored-review");
  await page.getByLabel("What it is for").fill("Review saved notes");
  await page.getByLabel("Steps to follow").fill("1. Read only the requested note.");
  await page.getByLabel("Tools it may use (optional)").fill("read_file");
  page.on("dialog", dialog => dialog.accept());
  await page.getByRole("button", {name: "Save", exact: true}).click();
  await expect(page.getByText("Tool patterns: read_file")).toBeVisible();
  await expect(page).toHaveTitle("Chat skill-authoring");
  expect(calls.some(c => c.url.endsWith("/refresh"))).toBeFalsy();
  await page.getByRole("button", {name: "Use", exact: true}).click();
  await expect(page).toHaveTitle("Selected authored-review");
  expect(calls.some(c => c.url.endsWith("/refresh") && c.method === "POST")).toBeTruthy();
});
