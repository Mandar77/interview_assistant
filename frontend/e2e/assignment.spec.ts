/**
 * An employer assigns an assessment and the candidate actually gets it.
 * Location: frontend/e2e/assignment.spec.ts
 *
 * This is the flow that had no browser coverage and the most defects.
 *
 * `test_platform_e2e.py` already drives employer -> candidate -> recruiter
 * through FastAPI's TestClient, and it passed throughout the period when
 * assigning a candidate notified nobody -- because the route it calls never
 * sent an email and the button that would have was never wired to the route
 * that does. The gap was between the UI and the API, which is the one place
 * a TestClient cannot look.
 *
 * So the assertions here are deliberately about wiring rather than logic:
 * does pressing Assign reach the server, does the message it shows match what
 * actually happened, and does the assignment turn up on the other person's
 * screen.
 */

import { expect, test } from "@playwright/test";

import { captureDialog, identity, PASSWORD, RUN, signUp } from "./helpers";

test("assigning an assessment puts it on the candidate's workspace", async ({ browser }) => {
  const employer = identity("emp");
  const candidate = identity("cand");
  const title = `E2E Assessment ${RUN}`;

  // --- the employer, in their own browser context ------------------------
  const employerCtx = await browser.newContext();
  const employerPage = await employerCtx.newPage();
  const dialog = captureDialog(employerPage);

  await signUp(employerPage, employer, "Employer", `E2E Org ${RUN}`);
  await expect(employerPage).toHaveURL(/\/employer/);

  await employerPage
    .getByPlaceholder(/Name a new assessment/i)
    .fill(title);
  await employerPage.getByRole("button", { name: "Create", exact: true }).click();

  // Creating opens the builder for the new assessment.
  await expect(employerPage).toHaveURL(/\/employer\/assessments\//, { timeout: 20_000 });

  // Publish is disabled until there is something to answer, so add the one
  // question type that needs no model to produce.
  await employerPage.getByRole("button", { name: /Add MCQ section/i }).click();
  const publish = employerPage.getByRole("button", { name: "Publish", exact: true });
  await expect(publish).toBeEnabled();
  await publish.click();

  // Assigning is refused before publish, so this box only appears after it.
  const usernames = employerPage.getByPlaceholder(/comma or space separated/i);
  await expect(usernames).toBeVisible({ timeout: 20_000 });
  await usernames.fill(candidate.username);
  await employerPage.getByRole("button", { name: "Assign", exact: true }).click();

  await expect
    .poll(() => dialog.text(), { timeout: 20_000 })
    .toMatch(/Assigned to 1 candidate/i);

  // The candidate has no account yet, so nobody could be emailed -- and the
  // message has to say so rather than implying an invite went out. This is
  // the assertion that would have failed before the invite work.
  expect(dialog.text()).toMatch(/have not been told|no account/i);

  await employerCtx.close();

  // --- the candidate, in a separate context with its own storage ---------
  const candidateCtx = await browser.newContext();
  const candidatePage = await candidateCtx.newPage();

  await signUp(candidatePage, candidate, "Candidate");
  await candidatePage.goto("/workspace");

  // Assignments are matched by username as well as by id, which is what makes
  // "assign someone who has not signed up yet" work at all.
  await expect(candidatePage.getByText(title)).toBeVisible({ timeout: 20_000 });
  await expect(candidatePage.getByText(/No assessments assigned/i)).toHaveCount(0);

  await candidateCtx.close();
});

test("a candidate with nothing assigned is told so, not shown a blank page", async ({ page }) => {
  const lonely = identity("solo");
  await signUp(page, lonely, "Candidate");
  await page.goto("/workspace");

  await expect(page.getByText(/No assessments assigned/i)).toBeVisible({ timeout: 20_000 });
});

test("the employer area is closed to a candidate", async ({ page }) => {
  // Route guards live entirely in the browser; no API test can see them.
  const intruder = identity("nosy");
  await signUp(page, intruder, "Candidate");
  await page.goto("/employer");

  await expect(page).not.toHaveURL(/\/employer$/, { timeout: 20_000 });
});

test.describe("signing in again", () => {
  test("a session survives a reload", async ({ page }) => {
    // Auth rehydration from storage is browser-only behaviour, and getting it
    // wrong logs everyone out on refresh.
    const who = identity("stay");
    await signUp(page, who, "Candidate");
    await page.goto("/workspace");
    await page.reload();

    await expect(page).toHaveURL(/\/workspace/);
    await expect(page.getByText(/Assigned assessments/i)).toBeVisible({ timeout: 20_000 });
    expect(PASSWORD.length).toBeGreaterThan(7);
  });
});
