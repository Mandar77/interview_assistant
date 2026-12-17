/**
 * useSkeletonHandoff — when a placeholder is worth showing.
 * Location: frontend/src/ui/useSkeletonHandoff.test.tsx
 *
 * Every assertion here is about a placeholder NOT appearing, or not leaving
 * yet. The happy path — a slow load shows a skeleton — is the one case the
 * old code already got right.
 */
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useSkeletonHandoff, SKELETON_DELAY_MS, SKELETON_MINIMUM_MS } from "./useSkeletonHandoff";

function Probe({ loading }: { loading: boolean }) {
  const handoff = useSkeletonHandoff(loading);
  return (
    <div>
      {handoff.pending ? (
        handoff.placeholder ? <p>placeholder</p> : null
      ) : (
        <p>content</p>
      )}
    </div>
  );
}

const shown = () => screen.queryByText("placeholder") !== null;
const content = () => screen.queryByText("content") !== null;

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("a load that finishes quickly", () => {
  it("shows no placeholder at all, at any point after", () => {
    // The flicker this exists to remove: a grey block that appears and
    // vanishes inside three frames reads as a rendering fault, and is
    // strictly worse than having shown nothing.
    //
    // Stepped rather than jumped. Advancing straight to +1000ms and
    // asserting the end state passes even if the armed timer was never
    // cleared — it fires at 150ms, puts a skeleton up over content that had
    // already arrived, and takes it down again 300ms later, all inside the
    // jump. The bug is entirely in the middle.
    const { rerender } = render(<Probe loading />);
    act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS - 20));
    expect(shown()).toBe(false);

    rerender(<Probe loading={false} />);
    for (let t = 0; t < 1000; t += 25) {
      act(() => void vi.advanceTimersByTime(25));
      expect(shown()).toBe(false);
    }
    expect(content()).toBe(true);
  });

  it("does not hold the content back by even one tick", () => {
    // The minimum only applies once a placeholder has been shown. Applying
    // it unconditionally would add 300ms of nothing to every fast load —
    // and routing the never-shown case through the same timer, even at zero
    // delay, still costs a macrotask on every load in the app.
    const { rerender } = render(<Probe loading />);
    act(() => void vi.advanceTimersByTime(50));

    rerender(<Probe loading={false} />);

    // No timer advanced: the handover happens in the effect, not on a tick.
    expect(content()).toBe(true);
  });
});

describe("a load that takes a while", () => {
  it("shows the placeholder once the delay has passed", () => {
    render(<Probe loading />);
    expect(shown()).toBe(false);

    act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS + 10));

    expect(shown()).toBe(true);
    expect(content()).toBe(false);
  });

  it("keeps it up for its minimum, so it cannot flicker either", () => {
    const { rerender } = render(<Probe loading />);
    act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS + 10));
    expect(shown()).toBe(true);

    // Finishes 20ms after the placeholder appeared.
    rerender(<Probe loading={false} />);
    act(() => void vi.advanceTimersByTime(20));
    expect(shown()).toBe(true);
    expect(content()).toBe(false);

    act(() => void vi.advanceTimersByTime(SKELETON_MINIMUM_MS));
    expect(shown()).toBe(false);
    expect(content()).toBe(true);
  });

  it("hands over at once when it has already been up long enough", () => {
    const { rerender } = render(<Probe loading />);
    act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS + SKELETON_MINIMUM_MS + 500));

    rerender(<Probe loading={false} />);
    act(() => void vi.advanceTimersByTime(0));

    expect(content()).toBe(true);
  });
});

describe("the ordinary cases", () => {
  it("shows content immediately when it was never loading", () => {
    render(<Probe loading={false} />);
    expect(content()).toBe(true);
    expect(shown()).toBe(false);
  });

  it("goes back to pending when a refetch starts", () => {
    const { rerender } = render(<Probe loading={false} />);
    expect(content()).toBe(true);

    rerender(<Probe loading />);
    act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS + 10));

    expect(content()).toBe(false);
    expect(shown()).toBe(true);
  });

  it("drops its timer on unmount", () => {
    const { unmount } = render(<Probe loading />);
    unmount();
    expect(() => act(() => void vi.advanceTimersByTime(5000))).not.toThrow();
  });
});
