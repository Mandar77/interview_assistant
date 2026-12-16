/**
 * A candidate sits the assessment, and the answer is actually graded.
 * Location: frontend/e2e/attempt.spec.ts
 *
 * assignment.spec.ts stops at "the assessment appears on their workspace".
 * This is the other half: starting it, answering, submitting, and the result
 * reaching the employer.
 *
 * The assertion that earns its place is the SCORE. "A score screen appeared"
 * is satisfied by a page that renders a number it was handed, and would pass
 * against a backend that graded nothing. So one test answers correctly and
 * expects 100, and another answers wrongly and expects 0 — together they say
 * the answer travelled, was graded on its merits, and came back. Either one
 * alone is satisfied by a constant.
 *
 * Why this is automatable at all: require_mic, require_camera,
 * require_screen_share and force_fullscreen all default to false, so a
 * default assessment needs no media permissions. An assessment that switched
 * them on would need a different setup, and that is worth knowing before
 * writing tests that silently never exercise it.
 */

import { expect, test, type Page } from "@playwright/test";

import { assignOneMcqAssessment, identity, signUp } from "./helpers";

/** Open the assigned assessment and get past the proctoring gate. */
async function startAttempt(page: Page, title: string): Promise<void> {
  await page.goto("/workspace");
  await expect(page.getByText(title)).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: "Start", exact: true }).click();

  await expect(page.getByRole("button", { name: /Begin assessment/i })).toBeVisible({
    timeout: 20_000,
  });
  await page.getByRole("button", { name: /Begin assessment/i }).click();
  await expect(page.getByText("New multiple-choice question")).toBeVisible({
    timeout: 20_000,
  });
}

/**
 * The /100 figure on the result screen.
 *
 * Anchored on the whole "<n>/100" string. Matching /\/100/ instead picks up
 * the inner <span> that holds only "/100", which parses to 0 for every score
 * — and the first version of this did exactly that, so the "a wrong answer
 * scores 0" test passed while the correct-answer one failed at 100.
 */
async function finalScore(page: Page): Promise<number> {
  await expect(page.getByRole("heading", { name: "Submitted" })).toBeVisible({
    timeout: 30_000,
  });
  const text = await page.getByText(/^\d+\/100$/).first().innerText();
  const score = Number(text.split("/")[0]);
  expect(Number.isFinite(score), `could not read a score from "${text}"`).toBe(true);
  return score;
}

test("a correct answer is graded as correct, end to end", async ({ browser }) => {
  const candidate = identity("sitter");
  const title = await assignOneMcqAssessment(browser, candidate.username);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  await startAttempt(page, title);

  // Option A is the correct one, per the MCQ the builder creates.
  await page.getByText("Option A", { exact: true }).click();
  await page.getByRole("button", { name: /Submit assessment/i }).click();

  expect(await finalScore(page)).toBe(100);
  await expect(page.getByText(/sent to the employer/i)).toBeVisible();

  await ctx.close();
});

test("a wrong answer is graded as wrong", async ({ browser }) => {
  // Without this, the test above is satisfied by a backend that returns 100
  // unconditionally — which is exactly the shape of bug a happy-path suite
  // never sees.
  const candidate = identity("wrong");
  const title = await assignOneMcqAssessment(browser, candidate.username);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  await startAttempt(page, title);

  await page.getByText("Option B", { exact: true }).click();
  await page.getByRole("button", { name: /Submit assessment/i }).click();

  expect(await finalScore(page)).toBe(0);

  await ctx.close();
});

test("a submitted assessment cannot be sat again", async ({ browser }) => {
  const candidate = identity("once");
  const title = await assignOneMcqAssessment(browser, candidate.username);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  await startAttempt(page, title);
  await page.getByText("Option A", { exact: true }).click();
  await page.getByRole("button", { name: /Submit assessment/i }).click();
  await finalScore(page);

  // Back on the workspace the card reports submitted and offers no way in.
  await page.goto("/workspace");
  await expect(page.getByText(title)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Submitted", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Resume", exact: true })).toHaveCount(0);

  await ctx.close();
});

test("leaving mid-attempt resumes rather than restarts", async ({ browser }) => {
  // An attempt that silently restarted would hand back the clock and lose the
  // answers, and nothing short of a browser can tell the difference.
  const candidate = identity("resume");
  const title = await assignOneMcqAssessment(browser, candidate.username);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  await startAttempt(page, title);
  await page.getByText("Option A", { exact: true }).click();

  await page.goto("/workspace");
  await expect(page.getByRole("button", { name: "Resume", exact: true })).toBeVisible({
    timeout: 20_000,
  });

  await ctx.close();
});
