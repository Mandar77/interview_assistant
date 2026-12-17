/**
 * Account and data rights, in a real browser.
 * Location: frontend/e2e/account.spec.ts
 *
 * A hold cannot be tested anywhere else. jsdom has no pointer: the unit
 * tests dispatch synthetic pointerdown and pointerup and fake the clock, so
 * what they prove is the state machine, not that a real press on a real
 * button for a real second reaches the server. That gap is exactly where a
 * destructive control must not be trusted on inference.
 *
 * These run against throwaway identities, as the rest of the suite does, so
 * the deletion test genuinely deletes.
 */
import { expect, test } from "@playwright/test";

import { identity, signUp, PASSWORD } from "./helpers";

/** Press the button and keep it pressed for `ms`, then release. */
async function pressAndHold(
  page: import("@playwright/test").Page,
  selector: string,
  ms: number,
) {
  const box = await page.locator(selector).boundingBox();
  if (!box) throw new Error(`${selector} is not visible`);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(ms);
  await page.mouse.up();
}

const DELETE_BUTTON = 'button:has-text("Delete my account")';

test("a short press deletes nothing", async ({ browser }) => {
  // The guarantee the whole control exists for. If this fails, the thing
  // shipped is a delete button with extra steps.
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const who = identity("holdshort");

  await signUp(page, who, "Candidate");
  await page.goto("/account");
  await expect(page.locator(DELETE_BUTTON)).toBeVisible();

  await pressAndHold(page, DELETE_BUTTON, 300);

  await expect(page.getByText(/keep holding until it fills/i)).toBeVisible();
  // Still signed in, still on the page, account intact.
  await expect(page).toHaveURL(/\/account/);
  await page.reload();
  await expect(page.locator(DELETE_BUTTON)).toBeVisible();

  await ctx.close();
});

test("a full hold deletes the account", async ({ browser }) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const who = identity("holdlong");

  await signUp(page, who, "Candidate");
  await page.goto("/account");
  await expect(page.locator(DELETE_BUTTON)).toBeVisible();

  // 1200ms is the hold; the margin covers a slow frame under CI load.
  await pressAndHold(page, DELETE_BUTTON, 1800);

  // Off the account page, and told that it worked. An irreversible action
  // that finishes by silently swapping in another page reads like a click
  // that did nothing.
  await expect(page).not.toHaveURL(/\/account/, { timeout: 20_000 });
  await expect(page.getByText(/have been deleted/i)).toBeVisible();

  // The account is gone on the server, not merely logged out in this tab.
  await page.goto("/login");
  await page.getByLabel(/Email or username/i).fill(who.username);
  await page.getByLabel(/^Password$/i).fill(PASSWORD);
  await page.getByRole("button", { name: /^Sign in$/i }).click();
  await expect(page.getByText(/invalid|incorrect|not found|credentials/i).first()).toBeVisible({
    timeout: 20_000,
  });
  await expect(page).toHaveURL(/\/login/);

  await ctx.close();
});

test("the export downloads the data the server holds", async ({ browser }) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const who = identity("exporter");

  await signUp(page, who, "Candidate");
  await page.goto("/account");

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: /Download my data/i }).click();
  const file = await download;

  expect(file.suggestedFilename()).toContain(who.username);
  await expect(page.getByText(/downloaded as JSON/i)).toBeVisible();

  await ctx.close();
});

test("an employer is told why, rather than shown a button that fails", async ({ browser }) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();

  await signUp(page, identity("acctemp"), "Employer", "Account Org");
  await page.goto("/account");

  await expect(page.getByText(/cannot be self-deleted/i)).toBeVisible();
  await expect(page.locator(DELETE_BUTTON)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Download my data/i })).toBeVisible();

  await ctx.close();
});
