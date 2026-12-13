import { test, expect } from "@playwright/test";
test("profile → sources → preview → partial collection → shortlist → saved decision", async ({ page }) => {
  let profile: any = null, decision = { stage: "new", reason: "" };
  const calls: any[] = [];
  const job = () => ({ id: "authored", titles: ["Python Engineer"], companies: ["Example Company"], ...decision,
    verdict: "needs_review", constraints: [{ constraint: "countries", state: "unknown" }], unknown_fields: ["description"], conflicting_fields: [], evidence_matches: [],
    sources: [{ url: "https://example.invalid/job", source: "authored", retrieved_at: "2026-12-13T00:00:00Z" }] });
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname !== "/api/workspace/jobs") return route.continue();
    const body = route.request().postDataJSON(); calls.push(body);
    let response: any;
    if (body.action === "status") response = { profile, stages: ["new", "interested", "rejected", "applied", "interview", "closed"], pipeline: { jobs: profile ? [job()] : [] }, source_settings: { gmail_configured: true, gmail_query: "", google_services: ["gmail"] } };
    if (body.action === "save-profile") response = profile = { revision: "authored-revision", profile: body.profile };
    if (body.action === "gmail-labels") response = { labels: [{ id: "L1", name: "Authored alerts" }] };
    if (body.action === "collect-plan") response = body.live ? { status: "limited", requests: 1, pages: 1, records: 1, sources: { himalayas: { status: "partial", done: false, records: 1, warnings: ["collection_limit_reached"] } } } : { status: "plan_only", plan: body.plan };
    if (body.action === "shortlist") response = { jobs: [job()], discovery_status: "incomplete", archived_jobs: 0, expired_jobs: 0 };
    if (body.action === "mark") { decision = { stage: body.stage, reason: body.reason }; response = { saved: true }; }
    return route.fulfill({ json: response });
  });
  await page.goto("/tests/harness.html");
  await expect(page.getByRole("heading", { name: "Start with what matters to you" })).toBeVisible();
  expect(calls.every(c => c.action === "status")).toBeTruthy();
  await page.getByRole("button", { name: "Add experience" }).click();
  await expect(page.getByLabel("Stable evidence ID")).toHaveCount(0);
  await page.getByRole("button", { name: "Remove evidence 1" }).click();
  await page.getByLabel("Target roles, separated by commas").fill("Python Engineer, Staff Engineer");
  await page.getByLabel("I accept this profile and its constraints.").check();
  await page.getByRole("button", { name: "Save profile & choose sources" }).click();
  expect(profile.profile.target_titles).toEqual(["Python Engineer", "Staff Engineer"]);
  await page.getByLabel("Search keyword").fill("Python");
  await page.getByLabel("Gmail · selected job alerts").check();
  await page.getByRole("button", { name: "Load Gmail labels (read-only)" }).click();
  await page.getByLabel("Dedicated job-alert label", { exact: true }).selectOption("L1");
  await page.getByRole("button", { name: "Preview collection plan" }).click();
  expect(calls.filter(c => c.action === "collect-plan").every(c => !c.live)).toBeTruthy();
  await page.getByRole("button", { name: "Start read-only collection" }).click();
  await expect(page.getByText("himalayas: partial")).toBeVisible();
  await page.getByRole("button", { name: "Review saved shortlist" }).click();
  await page.getByText("Why this assessment?").click();
  await expect(page.getByText("No literal career-evidence matches. Fit remains unestablished.")).toBeVisible();
  await page.screenshot({ path: "/tmp/atrm-job-ui-shortlist.png", fullPage: true });
  await page.getByLabel("Stage", { exact: true }).selectOption("interested");
  await page.getByLabel("Reason", { exact: true }).fill("Review the missing description first.");
  await page.getByRole("button", { name: "Save decision", exact: true }).click();
  await page.getByRole("button", { name: /5\s*Decisions/ }).click();
  await expect(page.locator("p").filter({ hasText: "Review the missing description first." })).toBeVisible();
  await page.screenshot({ path: "/tmp/atrm-job-ui-desktop.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("heading", { name: "Your saved decisions" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: "/tmp/atrm-job-ui-mobile.png", fullPage: true });
});

test("saved interrupted run loads without source calls and resumes its pinned plan", async ({ page }) => {
  const plan = { version: 1, sources: [{ id: "h", adapter: "himalayas", query: { keyword: "Authored" } }], limits: { requests: 2 } };
  const calls: any[] = [];
  await page.route("**/*", async route => {
    if (new URL(route.request().url()).hostname !== "127.0.0.1") return route.abort();
    if (!route.request().url().endsWith("/api/workspace/jobs")) return route.continue();
    const body = route.request().postDataJSON(); calls.push(body);
    if (body.action === "status") return route.fulfill({ json: { profile: null, pipeline: { jobs: [] }, stages: [] } });
    if (body.action === "collection-status") {
      if (body.run === "missing") return route.fulfill({ status: 400, json: { error: "Unknown saved run" } });
      return route.fulfill({ json: { plan, status: "interrupted", requests: 1, pages: 1, records: 0, sources: { h: { status: "partial", records: 0, done: false } } } });
    }
    return route.fulfill({ json: { status: "finished", requests: 2, pages: 2, records: 0, sources: { h: { status: "ok", records: 0, done: true } } } });
  });
  await page.goto("/tests/harness.html");
  await page.getByRole("button", { name: /3\s*Collection/ }).click();
  await page.getByText("Inspect or resume a saved run").click();
  await page.getByLabel("Existing run ID").fill("missing");
  await page.getByRole("button", { name: "Load saved checkpoint" }).click();
  await expect(page.getByRole("alert")).toHaveText("Unknown saved run");
  await page.getByLabel("Existing run ID").fill("authored-run");
  await page.getByRole("button", { name: "Load saved checkpoint" }).click();
  await expect(page.getByRole("heading", { name: "Run: interrupted" })).toBeVisible();
  expect(calls.some(c => c.live)).toBeFalsy();
  await page.getByRole("button", { name: "Resume with remaining limits" }).click();
  await expect(page.getByRole("heading", { name: "Run: finished" })).toBeVisible();
  expect(calls.find(c => c.live)).toEqual({ action: "collect-plan", plan, run: "authored-run", live: true, resume: true });
});

 test("chat approval shows the bounded plan and results without internal ID entry", async ({ page }) => {
  await page.route("**/api/**", route => route.abort());
  await page.goto("/tests/harness.html?cards");
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Always this session" })).toHaveCount(0);
  await expect(page.getByText("Shared limits:", { exact: true })).toBeVisible();
  await expect(page.getByText("Exact plan and internal reference", { exact: true })).toBeVisible();
  await expect(page.getByText("himalayas: partial", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Engineer", exact: true })).toBeVisible();
  await expect(page.getByText("Missing: description")).toBeVisible();
  await page.screenshot({ path: "/tmp/atrm-chat-job-cards.png", fullPage: true });
 });
