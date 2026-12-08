/**
 * Score helper tests.
 * Location: frontend/src/lib/utils.test.ts
 *
 * These functions decide what a candidate reads about their own performance,
 * and they are the place where "no combined score" is actually enforced in the
 * UI. Worth pinning: the thresholds are product decisions, not arithmetic, and
 * a silent edit to one changes what "Strong" means without changing any test
 * unless the thresholds are asserted directly.
 *
 * The boundary cases matter most. An off-by-one at 75 moves a candidate
 * between "Adequate" and "Strong" on an identical answer.
 */
import { describe, expect, it } from "vitest";

import { cn, formatScore, getScoreColor, getScoreLabel, getScoreTone } from "./utils";

describe("formatScore", () => {
  it("renders an em dash rather than 0 when a score is absent", () => {
    // An engine that could not be assessed must not read as a score of zero:
    // "no microphone" and "said nothing useful" are different outcomes, and
    // showing 0 for the first is a false accusation.
    expect(formatScore(null)).toBe("—");
    expect(formatScore(undefined)).toBe("—");
  });

  it("renders an em dash for values that are not finite", () => {
    expect(formatScore(NaN)).toBe("—");
    expect(formatScore(Infinity)).toBe("—");
  });

  it("rounds to a whole number", () => {
    expect(formatScore(72.4)).toBe("72");
    expect(formatScore(72.5)).toBe("73");
    expect(formatScore(0)).toBe("0");
  });

  it("keeps a real zero distinct from an absent score", () => {
    expect(formatScore(0)).toBe("0");
    expect(formatScore(null)).not.toBe("0");
  });
});

describe("getScoreLabel", () => {
  it.each([
    [100, "Exceptional"],
    [90, "Exceptional"],
    [89, "Strong"],
    [75, "Strong"],
    [74, "Adequate"],
    [60, "Adequate"],
    [59, "Weak"],
    [40, "Weak"],
    [39, "Poor"],
    [0, "Poor"],
  ])("labels %i as %s", (score, label) => {
    expect(getScoreLabel(score)).toBe(label);
  });

  it("says 'Not assessed' rather than guessing when there is no score", () => {
    expect(getScoreLabel(null)).toBe("Not assessed");
    expect(getScoreLabel(undefined)).toBe("Not assessed");
  });
});

describe("score colours", () => {
  it("maps bands to tokens, never to raw colour values", () => {
    // The design system allows exactly one source for colour. A literal hex
    // here would survive a theme change and be wrong in one of the two modes.
    for (const score of [0, 39, 40, 59, 60, 74, 75, 100]) {
      expect(getScoreTone(score)).toMatch(/^var\(--/);
      expect(getScoreColor(score)).toMatch(/^text-\[var\(--/);
    }
  });

  it("uses the muted token for an absent score, not an alarming one", () => {
    expect(getScoreTone(null)).toBe("var(--text-muted)");
    expect(getScoreColor(null)).toContain("--text-muted");
  });

  it("agrees with getScoreLabel about where the bands fall", () => {
    // Two functions, one set of thresholds. They drift apart silently unless
    // something asserts they agree: a score labelled "Strong" printed in the
    // warning colour is the visible symptom.
    expect(getScoreTone(75)).toBe("var(--success)");
    expect(getScoreLabel(75)).toBe("Strong");
    expect(getScoreTone(74)).not.toBe("var(--success)");
  });
});

describe("cn", () => {
  it("lets a later class win a Tailwind conflict", () => {
    // This is the whole reason tailwind-merge is a dependency: plain
    // concatenation leaves both classes and the winner depends on stylesheet
    // order, which is not something a component should have to reason about.
    expect(cn("px-2", "px-4")).toBe("px-4");
  });

  it("drops falsy values so conditional classes stay readable", () => {
    expect(cn("a", false && "b", undefined, null, "c")).toBe("a c");
  });
});
