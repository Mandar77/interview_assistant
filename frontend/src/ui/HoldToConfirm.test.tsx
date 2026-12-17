/**
 * HoldToConfirm — the guarantees, not the animation.
 * Location: frontend/src/ui/HoldToConfirm.test.tsx
 *
 * What is worth asserting is every way the action must NOT fire: a press too
 * short, a finger that slid off, a scroll the browser took over, a keyboard
 * activation, a dialog closed, a word half-typed. A hold-to-confirm whose
 * only tested path is the happy one is a styled button.
 *
 * The clock is faked because the fill is driven from `performance.now()`
 * rather than by a CSS transition — see the component's header for why that
 * distinction is load-bearing under reduced motion. Faking it also lets the
 * halfway point be asserted, which is the thing that proves the fill tracks
 * real elapsed time rather than just starting and ending in the right place.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import HoldToConfirm from "./HoldToConfirm";

const HOLD = 1200;

function setup(onConfirm = vi.fn(), props: Record<string, unknown> = {}) {
  render(
    <HoldToConfirm
      onConfirm={onConfirm}
      confirmWord="delete"
      description="Everything goes."
      {...props}
    >
      Delete my account
    </HoldToConfirm>,
  );
  return { onConfirm, button: screen.getByRole("button", { name: /Delete my account/i }) };
}

describe("holding", () => {
  // Scoped to this block. The keyboard path opens a dialog, which is a React
  // state update, and a faked clock stops React's scheduler from flushing it
  // — the dialog never renders and the test times out waiting for a thing
  // the component did correctly.
  beforeEach(() => {
    vi.useFakeTimers({
      toFake: [
        "requestAnimationFrame",
        "cancelAnimationFrame",
        "performance",
        "Date",
        "setTimeout",
        "clearTimeout",
      ],
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("fires once the hold is complete", async () => {
    const { onConfirm, button } = setup();

    fireEvent.pointerDown(button);
    await vi.advanceTimersByTimeAsync(HOLD + 50);

    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("fills in step with the time actually elapsed", () => {
    // Not merely "starts empty, ends full". The fill is a progress readout,
    // and a readout that is right only at its endpoints is not one.
    //
    // Approximate because frames land on ~16ms boundaries: at 600ms of 1200
    // the last frame ran at 592, giving 0.4933. Asserting 0.5 exactly would
    // be asserting the frame rate rather than the behaviour.
    const { button } = setup();
    const fill = screen.getByTestId("hold-fill");
    const ratio = () => Number(/scaleX\(([\d.]+)\)/.exec(fill.style.transform)?.[1]);

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD / 2);
    expect(ratio()).toBeCloseTo(0.5, 1);

    vi.advanceTimersByTime(HOLD / 4);
    expect(ratio()).toBeCloseTo(0.75, 1);
  });

  it("does nothing when let go early", () => {
    const { onConfirm, button } = setup();

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD - 200);
    fireEvent.pointerUp(button);
    vi.advanceTimersByTime(2000);

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("says why nothing happened, rather than looking broken", () => {
    const { button } = setup();

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(200);
    fireEvent.pointerUp(button);

    expect(screen.getByRole("status")).toHaveTextContent(/keep holding/i);
  });

  it("drains back when let go, by handing the rail to CSS", () => {
    // The inline transform is what JavaScript was writing each frame. It has
    // to be removed, not set to zero: the class underneath carries both the
    // resting scaleX(0) and the transition that animates back to it.
    const { button } = setup();
    const fill = screen.getByTestId("hold-fill");

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD / 2);
    expect(fill.style.transform).not.toBe("");

    fireEvent.pointerUp(button);
    expect(fill.style.transform).toBe("");
    expect(fill.style.transition).toBe("");
  });

  it("cancels when the finger slides off", () => {
    // The pointer is deliberately not captured, so leaving the button is an
    // escape route. With capture it would not be, and there would be no way
    // out of a press once started.
    const { onConfirm, button } = setup();

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD / 2);
    fireEvent.pointerLeave(button);
    vi.advanceTimersByTime(2000);

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("cancels when the browser takes the gesture over for a scroll", () => {
    const { onConfirm, button } = setup();

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD / 2);
    fireEvent.pointerCancel(button);
    vi.advanceTimersByTime(2000);

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("ignores a press while disabled", () => {
    const { onConfirm, button } = setup(vi.fn(), { disabled: true });

    fireEvent.pointerDown(button);
    vi.advanceTimersByTime(HOLD + 500);

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("does not confirm after the component has gone", () => {
    // A frame loop left running past unmount still reaches its end, and
    // calls onConfirm — deleting an account for someone who navigated away
    // mid-press. The first version of this test removed the button from the
    // DOM and asserted nothing threw, which passes whether or not the loop
    // is cancelled: React nulls the ref on unmount, so the loop stops
    // writing either way and only the firing is observable.
    const onConfirm = vi.fn();
    const { unmount } = render(
      <HoldToConfirm onConfirm={onConfirm} confirmWord="delete" description="Everything goes.">
        Delete my account
      </HoldToConfirm>,
    );

    fireEvent.pointerDown(screen.getByRole("button", { name: /Delete my account/i }));
    vi.advanceTimersByTime(HOLD / 3);
    unmount();
    vi.advanceTimersByTime(HOLD * 2);

    expect(onConfirm).not.toHaveBeenCalled();
  });
});

describe("the keyboard path", () => {
  /**
   * A hold has no keyboard equivalent, and key repeat is not one — it is an
   * OS setting that someone with a tremor has very likely turned off. Enter
   * opens a typed confirmation instead: the same guarantee, by an input you
   * cannot produce by accident.
   */
  it("does not fire on Enter", () => {
    const { onConfirm, button } = setup();

    fireEvent.keyDown(button, { key: "Enter" });

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("opens a typed confirmation on Enter", async () => {
    setup();

    fireEvent.keyDown(screen.getByRole("button", { name: /Delete my account/i }), {
      key: "Enter",
    });

    expect(await screen.findByRole("dialog")).toHaveAccessibleName(/Confirm by typing/i);
  });

  it("opens it on Space too, without scrolling the page", () => {
    setup();
    const button = screen.getByRole("button", { name: /Delete my account/i });

    // Dispatched by hand rather than through fireEvent, because what is
    // being asserted is defaultPrevented on the event object itself: Space
    // on a button scrolls the page and synthesises a click, and both have to
    // be swallowed or the dialog opens underneath a scrolled viewport and is
    // immediately confirmed by the click.
    const event = new KeyboardEvent("keydown", {
      key: " ",
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      button.dispatchEvent(event);
    });

    expect(event.defaultPrevented).toBe(true);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("will not confirm until the word matches", async () => {
    const user = userEvent.setup();
    const { onConfirm } = setup();

    fireEvent.keyDown(screen.getByRole("button", { name: /Delete my account/i }), {
      key: "Enter",
    });
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: /Delete my account/i });

    expect(confirm).toBeDisabled();

    await user.type(screen.getByTestId("hold-confirm-word"), "delet");
    expect(confirm).toBeDisabled();

    await user.type(screen.getByTestId("hold-confirm-word"), "e");
    expect(confirm).toBeEnabled();

    await user.click(confirm);
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
  });

  it("accepts the word whatever case it is typed in", async () => {
    const user = userEvent.setup();
    const { onConfirm } = setup();

    fireEvent.keyDown(screen.getByRole("button", { name: /Delete my account/i }), {
      key: "Enter",
    });
    await user.type(await screen.findByTestId("hold-confirm-word"), "  DELETE ");
    await user.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: /Delete my account/i }),
    );

    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1));
  });

  it("forgets what was typed when the dialog is dismissed", async () => {
    const user = userEvent.setup();
    const { onConfirm } = setup();
    const open = () =>
      fireEvent.keyDown(screen.getByRole("button", { name: /Delete my account/i }), {
        key: "Enter",
      });

    open();
    await user.type(await screen.findByTestId("hold-confirm-word"), "delete");
    await user.click(screen.getByRole("button", { name: /Cancel/i }));

    expect(onConfirm).not.toHaveBeenCalled();

    open();
    expect(await screen.findByTestId("hold-confirm-word")).toHaveValue("");
  });
});
