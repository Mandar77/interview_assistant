/**
 * LiveInterviewDetails — the candidate's view of a booked interview.
 * Location: frontend/src/components/LiveInterviewDetails.test.tsx
 *
 * Three states, and the two that aren't "booked" are the ones worth
 * asserting. "Not scheduled yet" and "the time you had was cancelled" mean
 * different things to someone deciding whether to keep an afternoon free,
 * and collapsing them into one empty state is the easy mistake.
 */

import { beforeEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const { mySlots } = vi.hoisted(() => ({ mySlots: vi.fn() }));
vi.mock("../api/platform", () => ({ schedulerApi: { mySlots } }));

import LiveInterviewDetails from "./LiveInterviewDetails";

function slot(over: Record<string, unknown> = {}) {
  return {
    id: "slot-1",
    org_id: "org-1",
    candidate_username: "alice",
    interviewer: "Dana",
    start_time: "2027-01-04T10:00:00.000Z",
    end_time: "2027-01-04T11:00:00.000Z",
    meeting_link: "https://meet.example.com/abc-def",
    status: "scheduled",
    ...over,
  };
}

beforeEach(() => {
  mySlots.mockReset();
});

it("shows the time, the interviewer and the link", async () => {
  // The link is the whole point: it was generated and never shown to the
  // person expected to click it.
  mySlots.mockResolvedValue([slot()]);
  render(<LiveInterviewDetails />);

  expect(await screen.findByTestId("booked-interviews")).toBeInTheDocument();
  expect(screen.getByText(/With Dana/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Join the call/i })).toHaveAttribute(
    "href",
    "https://meet.example.com/abc-def",
  );
});

it("opens the call safely in a new tab", async () => {
  // An external link with target=_blank and no noopener hands the opener to
  // whatever is on the other end.
  mySlots.mockResolvedValue([slot()]);
  render(<LiveInterviewDetails />);

  const link = await screen.findByRole("link", { name: /Join the call/i });
  expect(link).toHaveAttribute("target", "_blank");
  expect(link.getAttribute("rel")).toMatch(/noopener/);
});

it("says nothing is booked yet rather than showing an empty box", async () => {
  mySlots.mockResolvedValue([]);
  render(<LiveInterviewDetails />);

  expect(await screen.findByText(/Not scheduled yet/i)).toBeInTheDocument();
  expect(screen.getByText(/will book a time/i)).toBeInTheDocument();
});

it("distinguishes a cancelled interview from one never booked", async () => {
  mySlots.mockResolvedValue([slot({ status: "cancelled" })]);
  render(<LiveInterviewDetails />);

  expect(await screen.findByText(/was cancelled/i)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Join the call/i })).not.toBeInTheDocument();
});

it("says a person scores this, not the system", async () => {
  mySlots.mockResolvedValue([]);
  render(<LiveInterviewDetails />);
  expect(
    await screen.findByText(/scored by the person who interviews you/i),
  ).toBeInTheDocument();
});

it("does not crash when the schedule cannot be loaded", async () => {
  mySlots.mockRejectedValue(new Error("offline"));
  render(<LiveInterviewDetails />);
  expect(await screen.findByText(/Not scheduled yet/i)).toBeInTheDocument();
});
