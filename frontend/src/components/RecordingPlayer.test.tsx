/**
 * RecordingPlayer — the reviewer's half.
 * Location: frontend/src/components/RecordingPlayer.test.tsx
 *
 * Most answers in an assessment are typed, so "there is no recording" is the
 * ordinary case and must not read as a failure. A reviewer who sees an error
 * where there is simply nothing to hear learns to ignore the control, which
 * costs them the one case where the audio actually matters.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { fetchPlayback } = vi.hoisted(() => ({ fetchPlayback: vi.fn() }));
vi.mock("../api/recordings", () => ({ fetchPlayback }));

import RecordingPlayer from "./RecordingPlayer";

beforeEach(() => {
  fetchPlayback.mockReset();
});

function renderPlayer() {
  render(<RecordingPlayer attemptId="att-1" questionId="q7" />);
}

it("does not fetch anything until asked", () => {
  // A drawer that pulled every answer's audio on open would move megabytes
  // through a 512 MB instance to be thrown away unheard.
  renderPlayer();
  expect(fetchPlayback).not.toHaveBeenCalled();
});

it("plays the recording once asked", async () => {
  fetchPlayback.mockResolvedValue({ url: "blob:answer-7", release: vi.fn() });
  const user = userEvent.setup();
  renderPlayer();

  await user.click(screen.getByRole("button", { name: /Play answer/i }));

  const audio = await screen.findByTestId("playback-q7");
  expect(audio).toHaveAttribute("src", "blob:answer-7");
});

it("says there is no recording rather than reporting an error", async () => {
  fetchPlayback.mockRejectedValue({ response: { status: 404 } });
  const user = userEvent.setup();
  renderPlayer();

  await user.click(screen.getByRole("button", { name: /Play answer/i }));

  expect(await screen.findByText(/No recording for this answer/i)).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("does report a real failure", async () => {
  fetchPlayback.mockRejectedValue({ response: { status: 500 } });
  const user = userEvent.setup();
  renderPlayer();

  await user.click(screen.getByRole("button", { name: /Play answer/i }));

  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i);
});

it("releases the object URL when it unmounts", async () => {
  const release = vi.fn();
  fetchPlayback.mockResolvedValue({ url: "blob:answer-7", release });
  const user = userEvent.setup();
  const { unmount } = render(<RecordingPlayer attemptId="att-1" questionId="q7" />);

  await user.click(screen.getByRole("button", { name: /Play answer/i }));
  await screen.findByTestId("playback-q7");
  unmount();

  // Otherwise a reviewer working through a queue accumulates one whole audio
  // blob per candidate for as long as the tab is open.
  expect(release).toHaveBeenCalled();
});
