/**
 * SegmentedControl.
 * Location: frontend/src/ui/SegmentedControl.test.tsx
 *
 * The indicator's geometry cannot be asserted here — jsdom reports every
 * offsetLeft and offsetWidth as 0, so the measurement that positions it
 * always produces the same answer. What this file pins is the semantics
 * that the two hand-rolled copies got wrong or missing, and that there is
 * exactly one indicator rather than one highlight per button. Whether it
 * actually slides is e2e/motion.spec.ts's job.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import SegmentedControl from "./SegmentedControl";

const LEVELS = [
  { value: "easy", label: "Easy" },
  { value: "medium", label: "Medium" },
  { value: "hard", label: "Hard" },
];

function Controlled({ onChange = vi.fn() }: { onChange?: (v: string) => void }) {
  const [value, setValue] = useState("medium");
  return (
    <SegmentedControl
      label="Difficulty"
      value={value}
      options={LEVELS}
      onChange={(v) => {
        setValue(v);
        onChange(v);
      }}
    />
  );
}

describe("SegmentedControl", () => {
  it("is a named group of radios, not a row of anonymous buttons", () => {
    // Both copies this replaces were plain buttons; the difficulty picker
    // carried no state attribute at all, so all three announced the same.
    render(<Controlled />);

    const group = screen.getByRole("radiogroup", { name: "Difficulty" });
    expect(within(group).getAllByRole("radio")).toHaveLength(3);
    expect(within(group).getByRole("radio", { name: "Medium" })).toBeChecked();
    expect(within(group).getByRole("radio", { name: "Easy" })).not.toBeChecked();
  });

  it("moves the checked state when another is picked", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Controlled onChange={onChange} />);

    await user.click(screen.getByRole("radio", { name: "Hard" }));

    expect(onChange).toHaveBeenCalledWith("hard");
    expect(screen.getByRole("radio", { name: "Hard" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Medium" })).not.toBeChecked();
  });

  it("draws one indicator, not one per segment", () => {
    // The point of the whole component: a single element that moves. Three
    // highlights that blink on and off is the thing being replaced, and it
    // would satisfy every other assertion in this file.
    render(<Controlled />);
    expect(screen.getAllByTestId("segmented-indicator")).toHaveLength(1);
  });

  it("keeps the indicator out of the accessibility tree", () => {
    render(<Controlled />);
    expect(screen.getByTestId("segmented-indicator")).toHaveAttribute("aria-hidden");
  });

  it("takes an explicit announced name for a terse or iconic label", () => {
    render(
      <SegmentedControl
        label="View"
        value="grid"
        onChange={vi.fn()}
        options={[
          { value: "grid", label: "▦", srLabel: "Grid view" },
          { value: "list", label: "☰", srLabel: "List view" },
        ]}
      />,
    );

    expect(screen.getByRole("radio", { name: "Grid view" })).toBeChecked();
  });

  it("survives an environment with no ResizeObserver", () => {
    // jsdom is that environment, so reaching this assertion at all is the
    // test. Unguarded, the effect throws on every render here and takes
    // every suite that mounts the home page with it.
    expect(typeof ResizeObserver).toBe("undefined");
    expect(() => render(<Controlled />)).not.toThrow();
  });
});
