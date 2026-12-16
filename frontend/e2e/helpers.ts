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

import { expect, type Page } from "@playwright/test";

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

export function identity(label: string): Identity {
  return {
    email: `${label}-${RUN}@e2e.example.com`,
    username: `${label}${RUN}`,
  };
}

/** Sign up through the real form, as a candidate or an employer. */
export async function signUp(
  page: Page,
  who: Identity,
  role: "Candidate" | "Employer",
  orgName?: string,
): Promise<void> {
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
