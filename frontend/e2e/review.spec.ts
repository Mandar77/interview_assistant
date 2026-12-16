/**
 * The employer end of the loop: read the attempt, decide, and have it stick.
 * Location: frontend/e2e/review.spec.ts
 *
 * This is the last flow with no browser coverage. The others end when the
 * candidate presses Submit; what happens after — a reviewer opening the
 * attempt, recording a verdict, and that verdict surviving a reload — is the
 * half the employer actually pays for.
 *
 * Backend tests cover `POST /recruiter/decision` thoroughly. What they cannot
 * see is whether the drawer that opens is the candidate the reviewer clicked,
 * whether the button is wired to the call it claims, and whether the result
 * is still there tomorrow. Every defect in this codebase lived in exactly
 * that gap.
 */

import { expect, test, type Page } from "@playwright/test";

import { identity, setupAssignedAssessment, signUp } from "./helpers";

/** Sit the assessment and answer correctly, so there is something to review. */
async function completeAttempt(page: Page, title: string): Promise<void> {
  await page.goto("/workspace");
  await expect(page.getByText(title)).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await page.getByRole("button", { name: /Begin assessment/i }).click();
  await expect(page.getByText("New multiple-choice question")).toBeVisible({
    timeout: 20_000,
  });
  await page.getByText("Option A", { exact: true }).click();
  await page.getByRole("button", { name: /Submit assessment/i }).click();
  await expect(page.getByRole("heading", { name: "Submitted" })).toBeVisible({
    timeout: 30_000,
  });
}

test("a reviewer opens a submitted attempt and advances the candidate", async ({
  browser,
}) => {
  const candidate = identity("reviewed");
  const setup = await setupAssignedAssessment(browser, candidate.username);

  // --- the candidate sits it --------------------------------------------
  const candidateCtx = await browser.newContext();
  const candidatePage = await candidateCtx.newPage();
  await signUp(candidatePage, candidate, "Candidate");
  await completeAttempt(candidatePage, setup.title);
  await candidateCtx.close();

  // --- the employer reviews it ------------------------------------------
  const page = setup.employerPage;
  await page.goto("/employer/recruiter");

  // The candidate has to actually appear in the queue. A panel that renders
  // an empty table is the failure this catches.
  await expect(page.getByText(candidate.username)).toBeVisible({ timeout: 20_000 });

  await page
    .getByRole("row", { name: new RegExp(candidate.username) })
    .getByRole("button", { name: "Review", exact: true })
    .click();

  const actions = page.getByTestId("decision-actions");
  await expect(actions).toBeVisible({ timeout: 20_000 });
  await actions.getByRole("button", { name: "Advance", exact: true }).click();

  // The verdict has to survive a reload: a decision that only exists in the
  // drawer's state is not a decision.
  await page.reload();
  await expect(page.getByText(candidate.username)).toBeVisible({ timeout: 20_000 });
  await expect(
    page.getByRole("row", { name: new RegExp(candidate.username) }),
  ).toContainText(/advance/i);

  await setup.close();
});

test("the queue does not show candidates from another organisation", async ({
  browser,
}) => {
  // Cross-tenant leakage is tested at the API, but the panel builds its own
  // query and a reviewer only ever sees what this page renders.
  const candidate = identity("theirs");
  const setup = await setupAssignedAssessment(browser, candidate.username);

  const candidateCtx = await browser.newContext();
  const candidatePage = await candidateCtx.newPage();
  await signUp(candidatePage, candidate, "Candidate");
  await completeAttempt(candidatePage, setup.title);
  await candidateCtx.close();

  const outsiderCtx = await browser.newContext();
  const outsider = await outsiderCtx.newPage();
  await signUp(outsider, identity("outsider"), "Employer", `Unrelated Org ${Date.now()}`);
  await outsider.goto("/employer/recruiter");

  // Give the queue the same chance to load that the test above allows it.
  await outsider.waitForTimeout(2_000);
  await expect(outsider.getByText(candidate.username)).toHaveCount(0);

  await outsiderCtx.close();
  await setup.close();
});
