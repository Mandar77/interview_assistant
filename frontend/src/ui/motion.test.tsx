/**
 * Tests for the two primitives that carry motion: Switch and Meter.
 * Location: frontend/src/ui/motion.test.tsx
 *
 * These exist because of a defect that no test, type check or linter could
 * have caught: markup that declared a transition over properties it never
 * changed. Three switch knobs moved by swapping `left-0.5` for `left-4` while
 * naming `transform`; six meters named five properties and changed `width`;
 * the theme toggle named five properties and changed `opacity`. Every one of
 * them rendered correctly and animated nothing.
 *
 * jsdom cannot prove the CSS half -- it does not load index.css and does not
 * compute animations -- so the split is deliberate:
 *
 *   here       the DOM contract the CSS keys off: `data-on`, `data-animate`,
 *              the `meter-fill` hook, and the clamped width
 *   e2e        the computed styles in a real browser, where a transform that
 *              does not change is visible as a transform that does not change
 *              (frontend/e2e/motion.spec.ts)
 *
 * Neither half is sufficient. The first would pass against CSS that does
 * nothing; the second would not say which component was wrong.
 */
import { render, screen } from "@testing-library/react";
import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { Meter, Switch } from "./index";

/** The knob is the only element in a Switch carrying `data-on`. */
function knob(container: HTMLElement): HTMLElement {
  const el = container.querySelector<HTMLElement>("[data-on]");
  if (!el) throw new Error("no switch knob rendered");
  return el;
}

describe("Switch", () => {
  it("states the position on the knob, where the CSS reads it", () => {
    const { container, rerender } = render(<Switch on={false} />);
    expect(knob(container)).toHaveAttribute("data-on", "false");

    rerender(<Switch on />);
    expect(knob(container)).toHaveAttribute("data-on", "true");
  });

  it("does not throw on first paint", () => {
    // A page of six switches, four of them already on, must not play four
    // throw animations while it is still loading. The animation is keyed off
    // `data-animate`, so its absence here is the whole guarantee.
    const { container } = render(<Switch on />);
    expect(knob(container)).not.toHaveAttribute("data-animate");
  });

  it("carries the direction of the change, so the throw runs the right way", () => {
    const { container, rerender } = render(<Switch on={false} />);

    rerender(<Switch on />);
    expect(knob(container)).toHaveAttribute("data-animate", "on");

    rerender(<Switch on={false} />);
    expect(knob(container)).toHaveAttribute("data-animate", "off");
  });

  it("stays still when something else on the page re-renders", () => {
    // The trap in the obvious implementation: gate the animation on "have we
    // mounted yet" rather than "did this switch change". Toggling any one
    // switch re-renders its siblings, and every sibling would throw itself
    // across for no reason. This is the test that distinguishes the two.
    function Pair() {
      const [count, setCount] = useState(0);
      return (
        <div>
          <button onClick={() => setCount((c) => c + 1)}>bump {count}</button>
          <span data-testid="unchanging">
            <Switch on />
          </span>
        </div>
      );
    }
    render(<Pair />);
    const still = knob(screen.getByTestId("unchanging"));
    expect(still).not.toHaveAttribute("data-animate");

    return userEvent.click(screen.getByRole("button")).then(() => {
      expect(screen.getByRole("button")).toHaveTextContent("bump 1");
      expect(still).not.toHaveAttribute("data-animate");
    });
  });

  it("is invisible to assistive tech", () => {
    // The state and the name belong on the focusable control that wraps this.
    // A role here would announce the same switch twice.
    const { container } = render(<Switch on />);
    expect(container.firstElementChild).toHaveAttribute("aria-hidden");
    expect(container.querySelector('[role="switch"]')).toBeNull();
  });
});

describe("Meter", () => {
  it("puts the width on the element the growth animation scales", () => {
    render(<Meter value={42} testId="bar" />);
    const fill = screen.getByTestId("bar");
    expect(fill).toHaveStyle({ width: "42%" });
    expect(fill).toHaveClass("meter-fill");
  });

  it("clamps out-of-range values instead of overflowing the track", () => {
    const { rerender } = render(<Meter value={150} testId="bar" />);
    expect(screen.getByTestId("bar")).toHaveStyle({ width: "100%" });

    rerender(<Meter value={-5} testId="bar" />);
    expect(screen.getByTestId("bar")).toHaveStyle({ width: "0%" });
  });

  it("reads a non-finite value as empty, never as NaN%", () => {
    // Scores arrive from the API and a division by zero upstream used to
    // reach the DOM as `width: NaN%`, which the browser drops -- leaving a
    // bar at its natural width, which is full. An unmeasured meter must read
    // empty, not complete.
    render(<Meter value={Number.NaN} testId="bar" />);
    expect(screen.getByTestId("bar")).toHaveStyle({ width: "0%" });
  });

  it("takes a computed tone or a token class, and is decorative either way", () => {
    const { container, rerender } = render(<Meter value={10} tone="rgb(1, 2, 3)" testId="bar" />);
    expect(screen.getByTestId("bar")).toHaveStyle({ background: "rgb(1, 2, 3)" });
    expect(container.firstElementChild).toHaveAttribute("aria-hidden");

    rerender(<Meter value={10} fillClassName="bg-[var(--warning)]" testId="bar" />);
    expect(screen.getByTestId("bar")).toHaveClass("bg-[var(--warning)]");
  });
});
