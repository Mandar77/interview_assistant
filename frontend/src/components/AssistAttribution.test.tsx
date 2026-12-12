/**
 * AssistAttribution behaviour tests.
 * Location: frontend/src/components/AssistAttribution.test.tsx
 *
 * The panel shows a candidate the attribution number their employer is
 * shown. What has to hold:
 *
 *   * three states, never collapsed. "No assistant was offered" renders
 *     NOTHING -- printing 0% there would claim unaided work on evidence
 *     nobody collected, which is the exact mistake the integrity column
 *     used to make with "Clean";
 *   * "offered and declined" is said out loud, because it is a point in
 *     the candidate's favour and otherwise invisible to them;
 *   * the matching lines are rendered, not just the percentage. A share
 *     with nothing under it is something you can only accept or deny;
 *   * the caveats appear in every state that shows a number, because a
 *     candidate given a confident figure and a reviewer given a hedged one
 *     is the worse half of transparency;
 *   * a failed request renders nothing rather than an error. This is
 *     context on a result the candidate already has.
 */
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AssistAttribution from "./AssistAttribution";
import type { AiUsage } from "../api/platform";

const getAttemptAttribution = vi.fn();
vi.mock("../api/assist", () => ({
  getAttemptAttribution: (...a: unknown[]) => getAttemptAttribution(...a),
}));

function usage(over: Partial<AiUsage> = {}): AiUsage {
  return {
    available: true,
    used: true,
    total_turns: 3,
    overall_agent_share: 0.8,
    notable: true,
    by_mode: { ask: 1, agent: 2 },
    redactions: 0,
    per_question: [
      {
        question_id: "q1",
        agent_share: 0.8,
        submitted_lines: 10,
        matched_lines: 8,
        agent_turns: 2,
        examples: ["seen = {}", "for index, value in enumerate(nums):"],
      },
    ],
    ...over,
  } as AiUsage;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("AssistAttribution", () => {
  it("shows the share, the line counts and the lines themselves", async () => {
    getAttemptAttribution.mockResolvedValue(usage());
    render(<AssistAttribution attemptId="att-1" />);

    expect(await screen.findByText(/80% agent/)).toBeInTheDocument();
    expect(
      screen.getByText(/80% of the code you submitted matched/),
    ).toBeInTheDocument();
    expect(screen.getByText(/8 of 10 lines/)).toBeInTheDocument();
    // The evidence, not a summary of it.
    expect(screen.getByText("seen = {}")).toBeInTheDocument();
    expect(
      screen.getByText("for index, value in enumerate(nums):"),
    ).toBeInTheDocument();
  });

  it("names the modes the messages were sent in", async () => {
    getAttemptAttribution.mockResolvedValue(usage());
    render(<AssistAttribution attemptId="att-1" />);

    expect(await screen.findByText(/3 messages/)).toBeInTheDocument();
    expect(screen.getByText(/1 ask, 2 agent/)).toBeInTheDocument();
  });

  it("renders nothing at all when no assistant was offered", async () => {
    // Not "0%", not "none": nothing. There is no record because nobody was
    // recording, and a zero here would be a claim about the candidate.
    getAttemptAttribution.mockResolvedValue(
      usage({ available: false, used: false, overall_agent_share: null, notable: false }),
    );
    const { container } = render(<AssistAttribution attemptId="att-1" />);

    await waitFor(() => expect(getAttemptAttribution).toHaveBeenCalled());
    expect(container.querySelector("[data-testid='assist-attribution']")).toBeNull();
    expect(screen.queryByText(/0%/)).not.toBeInTheDocument();
  });

  it("says so when the assistant was there and went unused", async () => {
    getAttemptAttribution.mockResolvedValue(
      usage({
        used: false,
        total_turns: 0,
        overall_agent_share: 0,
        notable: false,
        by_mode: {},
        per_question: [],
      }),
    );
    render(<AssistAttribution attemptId="att-1" />);

    expect(
      await screen.findByText(/available and you did not use it/),
    ).toBeInTheDocument();
    // And no percentage, which would read as a share of something.
    expect(screen.queryByText(/% agent/)).not.toBeInTheDocument();
  });

  it("reports refused requests for code without calling them a success", async () => {
    getAttemptAttribution.mockResolvedValue(usage({ redactions: 2 }));
    render(<AssistAttribution attemptId="att-1" />);

    expect(await screen.findByText(/2 requests asked for code/)).toBeInTheDocument();
    expect(screen.getByText(/were refused/)).toBeInTheDocument();
  });

  it("carries the same caveats the reviewer is given", async () => {
    getAttemptAttribution.mockResolvedValue(usage());
    render(<AssistAttribution attemptId="att-1" />);

    expect(
      await screen.findByText(/cannot tell someone who read and understood the code/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Using the assistant was allowed/)).toBeInTheDocument();
  });

  it("omits questions the assistant had no hand in", async () => {
    getAttemptAttribution.mockResolvedValue(
      usage({
        per_question: [
          {
            question_id: "q1",
            agent_share: 0.8,
            submitted_lines: 10,
            matched_lines: 8,
            agent_turns: 2,
            examples: ["seen = {}"],
          },
          {
            question_id: "q2",
            agent_share: 0,
            submitted_lines: 12,
            matched_lines: 0,
            agent_turns: 0,
            examples: [],
          },
        ],
      } as Partial<AiUsage>),
    );
    render(<AssistAttribution attemptId="att-1" />);

    expect(await screen.findByText(/8 of 10 lines/)).toBeInTheDocument();
    // A row reading "0% matched" invites reading the absence of a match as
    // a finding. The questions with nothing to show are simply not listed.
    expect(screen.queryByText(/0 of 12 lines/)).not.toBeInTheDocument();
  });

  it("stays silent when the request fails", async () => {
    // A 409 while the attempt is open, or any error: this is context on a
    // score the candidate already has, and it must not make a successful
    // submission look broken.
    getAttemptAttribution.mockRejectedValue(new Error("409"));
    const { container } = render(<AssistAttribution attemptId="att-1" />);

    await waitFor(() => expect(getAttemptAttribution).toHaveBeenCalled());
    expect(container.querySelector("[data-testid='assist-attribution']")).toBeNull();
  });
});
