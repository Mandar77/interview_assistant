/**
 * Proctoring only exists in a browser, so only a browser can test it.
 * Location: frontend/e2e/proctoring.spec.ts
 *
 * Tab-switch detection, blur, and the clipboard guard are DOM event
 * listeners. No backend test can reach them and jsdom only reaches the ones
 * a test hand-dispatches into a mocked tree — which is how the clipboard
 * guard shipped broken once already: `useProctoring` cancelled copy/paste on
 * `document`, Monaco handled it in the target phase first, and 92 passing
 * assertions sat on top of an editor where paste worked fine inside a
 * proctored attempt.
 *
 * Three things, and the third is the one people forget:
 *
 *   1. With the permission on, the behaviour happens.
 *   2. The event reaches the server, not just the console.
 *   3. With the permission OFF, nothing is reported. A guard that is always
 *      on regardless of the setting passes (1) and (2) perfectly.
 */

import { expect, test, type Page } from "@playwright/test";

import { assignOneMcqAssessment, identity, signUp } from "./helpers";

/** Start the attempt and return the id the server assigned it. */
async function startAndCaptureAttemptId(page: Page, title: string): Promise<string> {
  await page.goto("/workspace");
  await expect(page.getByText(title)).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: "Start", exact: true }).click();

  const started = page.waitForResponse(
    (r) => r.url().includes("/workspace/attempts/start") && r.ok(),
    { timeout: 20_000 },
  );
  await page.getByRole("button", { name: /Begin assessment/i }).click();
  const attemptId = (await (await started).json()).attempt_id as string;

  await expect(page.getByText("New multiple-choice question")).toBeVisible({
    timeout: 20_000,
  });
  return attemptId;
}

/** Proctoring events the server has recorded for this attempt. */
async function recordedEvents(page: Page, attemptId: string): Promise<string[]> {
  return page.evaluate(async (id) => {
    const token = localStorage.getItem("ia_token");
    const r = await fetch(`http://localhost:8000/api/v1/workspace/attempts/${id}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const body = await r.json();
    return (body.events ?? []).map((e: { type: string }) => e.type);
  }, attemptId);
}

test("losing focus during a proctored attempt is reported to the server", async ({ browser }) => {
  const candidate = identity("watched");
  const title = await assignOneMcqAssessment(browser, candidate.username, [
    "Block tab switching",
  ]);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  const attemptId = await startAndCaptureAttemptId(page, title);

  await page.evaluate(() => window.dispatchEvent(new Event("blur")));

  await expect
    .poll(() => recordedEvents(page, attemptId), { timeout: 20_000 })
    .toContain("tab_switch");

  await ctx.close();
});

test("an unproctored attempt reports nothing when focus is lost", async ({ browser }) => {
  // Without this, the test above is satisfied by a listener that is always
  // attached and ignores the permission entirely — which is the exact shape
  // of the require_screen_share bug: a toggle that reported as enforced and
  // was not wired to anything.
  const candidate = identity("unwatched");
  const title = await assignOneMcqAssessment(browser, candidate.username, []);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  const attemptId = await startAndCaptureAttemptId(page, title);

  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  // Give a report the same window the assertion above allows it.
  await page.waitForTimeout(2_000);

  expect(await recordedEvents(page, attemptId)).not.toContain("tab_switch");

  await ctx.close();
});

test("paste is cancelled in a proctored attempt and reported", async ({ browser }) => {
  const candidate = identity("paster");
  const title = await assignOneMcqAssessment(browser, candidate.username, [
    "Block copy / paste",
  ]);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  const attemptId = await startAndCaptureAttemptId(page, title);

  // Dispatched on document, cancelable, exactly as a real paste arrives.
  // The assertion is that the guard called preventDefault, which is what
  // actually stops the text landing.
  const prevented = await page.evaluate(() => {
    const ev = new ClipboardEvent("paste", { bubbles: true, cancelable: true });
    document.dispatchEvent(ev);
    return ev.defaultPrevented;
  });
  expect(prevented).toBe(true);

  await expect
    .poll(() => recordedEvents(page, attemptId), { timeout: 20_000 })
    .toContain("paste_blocked");

  await ctx.close();
});

test("paste is left alone when the assessment does not block it", async ({ browser }) => {
  const candidate = identity("freepaste");
  const title = await assignOneMcqAssessment(browser, candidate.username, []);

  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signUp(page, candidate, "Candidate");
  await startAndCaptureAttemptId(page, title);

  const prevented = await page.evaluate(() => {
    const ev = new ClipboardEvent("paste", { bubbles: true, cancelable: true });
    document.dispatchEvent(ev);
    return ev.defaultPrevented;
  });

  // Blocking paste on an assessment that did not ask for it is its own bug:
  // the candidate cannot use their own notes and nothing told them why.
  expect(prevented).toBe(false);

  await ctx.close();
});
