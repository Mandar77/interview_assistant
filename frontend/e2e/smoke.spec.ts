/**
 * The app boots, and the server decides what it offers.
 * Location: frontend/e2e/smoke.spec.ts
 *
 * The cheapest thing browser tests buy: proof that the bundle actually runs.
 * A unit suite can be entirely green while the app throws on mount -- a bad
 * import, a provider in the wrong order, a crash in an effect. None of that
 * is visible from jsdom with every module mocked.
 */

import { expect, test } from "@playwright/test";

test("the landing page renders without throwing", async ({ page }) => {
  const crashes: string[] = [];
  page.on("pageerror", (err) => crashes.push(String(err)));

  await page.goto("/");

  // Something real on the page, not just a 200.
  await expect(page.getByRole("button", { name: /start|begin|practice/i }).first())
    .toBeVisible();
  expect(crashes, `uncaught errors: ${crashes.join(" | ")}`).toEqual([]);
});

test("the API is reachable from the browser, CORS included", async ({ page }) => {
  // CORS failures are invisible to every test that does not use a browser,
  // and they are the classic way a deploy breaks while CI stays green.
  const failures: string[] = [];
  page.on("requestfailed", (req) => {
    if (req.url().includes("/api/")) failures.push(`${req.url()} ${req.failure()?.errorText}`);
  });

  await page.goto("/");
  const config = await page.evaluate(async () => {
    const r = await fetch("http://localhost:8000/api/v1/config");
    return { ok: r.ok, body: await r.json() };
  });

  expect(config.ok).toBe(true);
  expect(config.body).toHaveProperty("features");
  expect(failures, `failed API calls: ${failures.join(" | ")}`).toEqual([]);
});

test("the interview types offered match what the server says it can do", async ({ page }) => {
  // The home page hides a type the backend cannot serve. Asserting the two
  // agree is the whole point: a unit test can only check the component
  // against a fixture it was handed.
  await page.goto("/");
  const features = await page.evaluate(async () => {
    const r = await fetch("http://localhost:8000/api/v1/config");
    return (await r.json()).features as Record<string, boolean>;
  });

  const coding = page.getByText(/coding/i).first();
  if (features.oa_questions === false) {
    await expect(coding).toHaveCount(0);
  } else {
    await expect(coding).toBeVisible();
  }
});
