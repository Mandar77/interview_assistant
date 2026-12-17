/**
 * Motion, measured in a real browser.
 * Location: frontend/e2e/motion.spec.ts
 *
 * design-audit/MOTION.md records a hand-run audit: open the built app in a
 * browser, read computed styles off the live document, check every duration
 * resolves to a token. It found the app clean. It was not — three switch
 * knobs, six meters and the theme toggle all declared transitions over
 * properties that never changed, and two meters ran at 500ms and one at
 * 700ms, over a documented 300ms ceiling. The audit missed them because it
 * asked what the durations *were* and never asked whether the property
 * carrying the change was in the list.
 *
 * So the audit runs here instead, on every push, and asks both questions.
 * A duration nobody can observe is not a styling nit: it is a feature that
 * was built, reviewed, merged and never worked.
 */
import { expect, test } from "@playwright/test";

import { identity, signUp, RUN } from "./helpers";

/**
 * Every duration the design system defines, as the browser reports it.
 *
 * Kept as a literal list rather than read from the stylesheet on purpose: a
 * test that derives its expectation from the thing under test cannot fail.
 * If a token legitimately changes, this list changes with it, in the same
 * commit, visibly.
 */
const TRANSITION_DURATIONS = new Set(["0.1s", "0.15s", "0.2s", "0.3s", "0.4s"]);
const ANIMATION_DURATIONS = new Set(["0.2s", "0.3s", "0.4s", "1.4s"]);

/** Collect every non-zero duration on the page, with the element it is on. */
async function durationsOnPage(page: import("@playwright/test").Page) {
  return page.evaluate(() => {
    const seen: { kind: string; value: string; where: string }[] = [];
    for (const el of Array.from(document.querySelectorAll("*"))) {
      const s = getComputedStyle(el);
      const describe = () =>
        `${el.tagName.toLowerCase()}${el.className && typeof el.className === "string" ? "." + el.className.trim().split(/\s+/).slice(0, 3).join(".") : ""}`;
      for (const raw of s.transitionDuration.split(",")) {
        const value = raw.trim();
        // 0s means the element has no transition. transition-property
        // reports "all" for every element that never animates, which is what
        // made the earlier audit's first pass report 129 false findings.
        if (value && value !== "0s") seen.push({ kind: "transition", value, where: describe() });
      }
      for (const raw of s.animationDuration.split(",")) {
        const value = raw.trim();
        if (value && value !== "0s") seen.push({ kind: "animation", value, where: describe() });
      }
    }
    return seen;
  });
}

test("the switch knob actually moves", async ({ browser }) => {
  // The regression test for the original defect. The knob was positioned by
  // swapping Tailwind's `left-0.5` for `left-4` while the transition list
  // named `transform`, so the declared animation ran on a property that
  // never changed and the knob teleported. Asserting the rendered state flips
  // would not have caught that: `data-on` and the old `left` class both
  // flipped correctly. Only the computed transform tells them apart.
  const ctx = await browser.newContext();
  const page = await ctx.newPage();

  await signUp(page, identity("motionemp"), "Employer", `Motion Org ${RUN}`);
  await page.getByPlaceholder(/Name a new assessment/i).fill(`Motion ${RUN}`);
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page).toHaveURL(/\/employer\/assessments\//, { timeout: 20_000 });

  const toggle = page.getByRole("button", { name: /Block tab switching/i });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");

  const knob = toggle.locator(".switch-knob");
  const pose = () => knob.evaluate((el) => getComputedStyle(el).transform);
  const animation = () =>
    knob.evaluate((el) => {
      const s = getComputedStyle(el);
      return `${s.animationName} ${s.animationDuration}`;
    });

  expect(await pose()).toBe("matrix(1, 0, 0, 1, 0, 0)");
  expect(await animation()).toBe("none 0s");

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");

  // Poll for the resting pose rather than for "anything different". The
  // first draft asserted only that the transform had changed, which passes
  // on the first frame of the throw and then read a second time -- landing
  // mid-flight on matrix(1.06619, 0, 0, 1, 14.2981, 0). That reading is the
  // squash caught in the act, and a useful thing to have seen, but a test
  // that samples a moving value needs to name the value it is waiting for.
  //
  // 16px of travel: one knob width, which is exactly the distance across a
  // 36px track with 2px of inset either side of a 16px knob. With the old
  // `left`-based positioning this stays at the identity matrix forever, so
  // this poll is what fails if anyone reintroduces it.
  await expect.poll(pose, { timeout: 5_000 }).toBe("matrix(1, 0, 0, 1, 16, 0)");

  // animation-name survives the animation's active phase -- it is still the
  // declared value once the throw has finished -- so this is a stable way to
  // assert the stretch is wired up without racing the 200ms it runs for.
  expect(await animation()).toBe("knob-throw-on 0.2s");

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect.poll(pose, { timeout: 5_000 }).toBe("matrix(1, 0, 0, 1, 0, 0)");
  expect(await animation()).toBe("knob-throw-off 0.2s");

  await ctx.close();
});

test("the segmented indicator slides rather than blinking", async ({ page }) => {
  // jsdom reports every offsetLeft and offsetWidth as 0, so the measurement
  // that positions the indicator always produces the same answer there. A
  // real layout is the only place this can be checked, and the home page is
  // public, so no account is needed to reach one.
  await page.goto("/");

  const group = page.getByRole("radiogroup", { name: "Difficulty" });
  const indicator = group.getByTestId("segmented-indicator");
  const pose = () => indicator.evaluate((el) => getComputedStyle(el).transform);

  await expect(indicator).toHaveCount(1);
  const atMedium = await pose();

  await group.getByRole("radio", { name: "hard" }).click();
  await expect(group.getByRole("radio", { name: "hard" })).toBeChecked();
  await expect.poll(pose, { timeout: 5_000 }).not.toBe(atMedium);

  // One element that moved, not a highlight that was switched off and
  // another switched on — which is what this replaces and what every
  // non-visual assertion would be equally happy with.
  await expect(indicator).toHaveCount(1);

  await group.getByRole("radio", { name: "easy" }).click();
  await expect.poll(pose, { timeout: 5_000 }).toBe("matrix(1, 0, 0, 1, 0, 0)");
});

test("every duration in the app resolves to a token", async ({ browser }) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();

  await signUp(page, identity("motionsweep"), "Employer", `Sweep Org ${RUN}`);

  for (const where of ["the dashboard", "the builder"]) {
    if (where === "the builder") {
      await page.getByPlaceholder(/Name a new assessment/i).fill(`Sweep ${RUN}`);
      await page.getByRole("button", { name: "Create", exact: true }).click();
      await expect(page).toHaveURL(/\/employer\/assessments\//, { timeout: 20_000 });
      await page.getByRole("button", { name: /Add MCQ section/i }).click();
    }

    const offenders = (await durationsOnPage(page)).filter(({ kind, value }) =>
      kind === "transition" ? !TRANSITION_DURATIONS.has(value) : !ANIMATION_DURATIONS.has(value),
    );
    expect(offenders, `untokenised durations on ${where}: ${JSON.stringify(offenders)}`).toEqual([]);
  }

  await ctx.close();
});
