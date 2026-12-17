/**
 * Shared helpers for the browser tests.
 * Location: frontend/e2e/helpers.ts
 *
 * The backend these run against keeps its JSON store in a directory under
 * backend/, and there is no env var to redirect it. Rather than clean up --
 * which races a server these tests do not own -- every run invents its own
 * identities, exactly as the Python suites do. A test that collides with a
 * previous run is a test that fails for a reason unrelated to the code.
 */

import { expect, type Browser, type Page } from "@playwright/test";

export const PASSWORD = "correct-horse-battery-staple";

/**
 * A suffix unique to this process, so two runs never share an account.
 *
 * crypto.randomUUID rather than Math.random: nothing security-relevant rests
 * on this -- it only keeps test accounts apart -- but CodeQL flags
 * Math.random as js/insecure-randomness, and an alert that can be deleted in
 * one line should be deleted rather than argued with. The argument costs more
 * than the fix, every time anyone reads the report.
 */
export const RUN = globalThis.crypto.randomUUID().replace(/-/g, "").slice(0, 12);

export interface Identity {
  email: string;
  username: string;
}

/**
 * Counted as well as labelled.
 *
 * RUN alone makes identities unique between runs but not within one: a helper
 * called from four tests handed all four the same account, and the second got
 * "Email already registered" — which reads as an app bug in the test that
 * happens to run second rather than as a fixture reused four times.
 */
let issued = 0;

export function identity(label: string): Identity {
  issued += 1;
  const tag = `${label}${RUN}x${issued}`;
  return { email: `${tag}@e2e.example.com`, username: tag };
}

/**
 * Every identity signs up from its own apparent address.
 *
 * Signup is limited to five per fifteen minutes per client, and the limiter
 * keys on X-Forwarded-For when it is present. Without this the suite shares
 * one bucket: it was already sitting exactly on the limit, so the sixth test
 * anyone added would have failed on the limiter rather than on the code, and
 * looked like a flaky app. The Python suites do the same thing for the same
 * reason -- it keeps the limiter switched on rather than working around it.
 */
let apparentClients = 0;

function nextClientAddress(): string {
  apparentClients += 1;
  // 203.0.113.0/24 is TEST-NET-3, reserved for documentation and examples.
  return `203.0.113.${apparentClients % 250}`;
}

/** Sign up through the real form, as a candidate or an employer. */
export async function signUp(
  page: Page,
  who: Identity,
  role: "Candidate" | "Employer",
  orgName?: string,
): Promise<void> {
  await page.context().setExtraHTTPHeaders({ "X-Forwarded-For": nextClientAddress() });
  await page.goto("/signup");
  await page.getByRole("button", { name: role, exact: true }).click();
  await page.getByPlaceholder("you@company.com").fill(who.email);
  await page.getByPlaceholder("janedoe").fill(who.username);
  if (role === "Employer") {
    await page.getByPlaceholder("Acme Inc.").fill(orgName ?? `Org ${RUN}`);
  }
  await page.getByPlaceholder("At least 8 characters").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();

  // Signup lands on the workspace for a candidate and the dashboard for an
  // employer; both leave /signup, which is the signal that it worked.
  await expect(page).not.toHaveURL(/\/signup/, { timeout: 20_000 });
}

/**
 * Capture the next native dialog's text instead of letting Playwright
 * dismiss it silently.
 *
 * The assign flow reports its outcome through window.alert, and what that
 * text says is the thing under test -- it used to claim candidates had been
 * invited when nothing had been sent.
 */
export function captureDialog(page: Page): { text: () => string | null } {
  let seen: string | null = null;
  page.on("dialog", async (dialog) => {
    seen = dialog.message();
    await dialog.accept();
  });
  return { text: () => seen };
}


/**
 * An employer signs up, builds a one-MCQ assessment, publishes it, and
 * assigns it to `candidateUsername`. Returns the assessment's title.
 *
 * Driven through the UI rather than the API on purpose: these tests exist
 * because the UI and the API disagreed, so setup that skipped the UI would
 * skip the thing most likely to be broken. The MCQ is the one question type
 * that needs no model to produce, which keeps the whole flow deterministic.
 */
export interface AssignedAssessment {
  title: string;
  /** Still signed in, so a test can come back and review the attempt. */
  employerPage: Page;
  close: () => Promise<void>;
}

/**
 * As `assignOneMcqAssessment`, but hands back the employer still signed in.
 *
 * The review flow needs the same employer who created the assessment, and a
 * helper that closed its own context forced a second signup that then could
 * not see the first one's org.
 */
export async function setupAssignedAssessment(
  browser: Browser,
  candidateUsername: string,
  permissions: string[] = [],
): Promise<AssignedAssessment> {
  const { title, page, ctx } = await buildAndAssign(browser, candidateUsername, permissions);
  return { title, employerPage: page, close: () => ctx.close() };
}

export async function assignOneMcqAssessment(
  browser: Browser,
  candidateUsername: string,
  /** Proctoring toggles to switch on in the builder, by their visible label. */
  permissions: string[] = [],
): Promise<string> {
  const { title, ctx } = await buildAndAssign(browser, candidateUsername, permissions);
  await ctx.close();
  return title;
}

async function buildAndAssign(
  browser: Browser,
  candidateUsername: string,
  permissions: string[],
) {
  const employer = identity("setupemp");
  const title = `Attempt Assessment ${RUN}`;

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  page.on("dialog", (d) => void d.accept());

  await signUp(page, employer, "Employer", `Attempt Org ${RUN}`);
  await page.getByPlaceholder(/Name a new assessment/i).fill(title);
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page).toHaveURL(/\/employer\/assessments\//, { timeout: 20_000 });

  await page.getByRole("button", { name: /Add MCQ section/i }).click();

  // The permission toggles are <button> elements rather than checkboxes, so
  // there is no .check() to call -- but they do carry aria-pressed, so the
  // click can be confirmed rather than assumed. They all default off.
  for (const label of permissions) {
    const toggle = page.getByRole("button", { name: new RegExp(label, "i") });
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
  }

  const publish = page.getByRole("button", { name: "Publish", exact: true });
  await expect(publish).toBeEnabled();
  await publish.click();

  const usernames = page.getByPlaceholder(/comma or space separated/i);
  await expect(usernames).toBeVisible({ timeout: 20_000 });
  await usernames.fill(candidateUsername);
  await page.getByRole("button", { name: "Assign", exact: true }).click();
  // The dialog handler above accepts it; wait for the box to clear so the
  // request has demonstrably completed before the context closes.
  await expect(usernames).toHaveValue("", { timeout: 20_000 });

  return { title, page, ctx };
}

