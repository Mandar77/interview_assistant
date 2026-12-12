/**
 * AttemptDefence behaviour tests.
 * Location: frontend/src/components/AttemptDefence.test.tsx
 *
 * This is the stage where a candidate accounts for the code they submitted,
 * and it is the half of the product's claim that was missing: without it the
 * platform reports how much of the code came from an agent and judges none
 * of it.
 *
 * What has to hold:
 *
 *   * the text box carries the stage on its own. A denied microphone, a
 *     speech service that is down or a browser with no MediaRecorder must
 *     cost the candidate nothing -- a hardware fault silently collapsing the
 *     whole measurement is the failure mode worth the most tests;
 *   * a transcript lands IN the text box rather than beside it, and stays
 *     editable. Being marked on a garbled transcript of your own words is
 *     the most enraging thing an assessment can do;
 *   * how the answer was captured is recorded either way, because a cohort
 *     that all fell back to typing is a broken microphone path and not a
 *     cohort of people who would not speak;
 *   * nothing to defend is not a screen. It ends the stage silently;
 *   * a failure here says the assessment was already scored. The candidate
 *     must never be trapped on a screen they cannot leave, and must never
 *     think the thing that broke was the thing they are marked on;
 *   * skipping is an explicit, recorded choice, and the button says the
 *     employer will see it.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AttemptDefence from "./AttemptDefence";

const startDefence = vi.fn();
const submitDefence = vi.fn();
const skipDefence = vi.fn();

vi.mock("../api/platform", () => ({
  workspaceApi: {
    startDefence: (...a: unknown[]) => startDefence(...a),
    submitDefence: (...a: unknown[]) => submitDefence(...a),
    skipDefence: (...a: unknown[]) => skipDefence(...a),
  },
}));

/**
 * The transcriber, under test control.
 *
 * Mocked rather than left to jsdom: the real hook opens a WebSocket on
 * mount, and a suite that spends its time failing to reach a socket tests
 * the network rather than the component.
 */
const socket = {
  isConnected: false,
  onQuestionEnded: undefined as
    | ((questionId: string, transcript: string) => void)
    | undefined,
  sendAudioChunk: vi.fn(),
  startQuestion: vi.fn(),
  endQuestion: vi.fn(),
};

vi.mock("../hooks/useSpeechWebSocket", () => ({
  useSpeechWebSocket: (opts: any) => {
    socket.onQuestionEnded = opts.onQuestionEnded;
    return {
      isConnected: socket.isConnected,
      currentQuestionId: null,
      sendAudioChunk: socket.sendAudioChunk,
      startQuestion: socket.startQuestion,
      endQuestion: socket.endQuestion,
      endSession: vi.fn(),
      ping: vi.fn(),
    };
  },
}));

const QUESTIONS = [
  {
    item: 0,
    index: 0,
    question_id: "q1",
    question: "You used a dict for `seen` rather than a list. What breaks if that changes?",
    focus: "design_choice",
    is_fallback: false,
  },
  {
    item: 0,
    index: 1,
    question_id: "q1",
    question: "What happens when the input list is empty?",
    focus: "edge_case",
    is_fallback: false,
  },
];

function pending(over: Record<string, unknown> = {}) {
  return {
    status: "pending",
    questions: QUESTIONS,
    expires_at: "2026-12-12T10:10:00+00:00",
    seconds_remaining: 600,
    used_fallback_questions: false,
    ...over,
  };
}

const outcome = {
  status: "completed",
  defence_score: 72,
  grounding_score: 81,
  asked: 2,
  answered: 2,
  late: false,
  results: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  socket.isConnected = false;
  startDefence.mockResolvedValue(pending());
  submitDefence.mockResolvedValue(outcome);
  skipDefence.mockResolvedValue({ status: "skipped" });
});

describe("AttemptDefence", () => {
  it("asks the first question and says the questions came from their code", async () => {
    render(<AttemptDefence attemptId="att-1" onComplete={vi.fn()} />);

    expect(await screen.findByText(/You used a dict for/)).toBeInTheDocument();
    expect(screen.getByText(/written from the code you just submitted/)).toBeInTheDocument();
    expect(screen.getByText(/Question 1 of 2/)).toBeInTheDocument();
  });

  it("carries the whole stage on the text box when speech is unavailable", async () => {
    const onComplete = vi.fn();
    const user = userEvent.setup();
    render(<AttemptDefence attemptId="att-1" onComplete={onComplete} />);

    await screen.findByText(/You used a dict for/);

    // The reason is said, not left for the candidate to work out.
    expect(screen.getByText(/Speech is unavailable/)).toBeInTheDocument();
    expect(screen.getByTestId("defence-record")).toBeDisabled();

    await user.type(screen.getByTestId("defence-answer"), "A list makes the lookup linear.");
    await user.click(screen.getByTestId("defence-next"));
    await user.type(screen.getByTestId("defence-answer"), "It returns an empty list.");
    await user.click(screen.getByTestId("defence-finish"));

    await waitFor(() => expect(submitDefence).toHaveBeenCalled());
    const [, answers] = submitDefence.mock.calls[0];
    expect(answers).toEqual([
      { item: 0, index: 0, answer: "A list makes the lookup linear.", channel: "typed" },
      { item: 0, index: 1, answer: "It returns an empty list.", channel: "typed" },
    ]);
    await waitFor(() => expect(onComplete).toHaveBeenCalledWith(outcome));
  });

  it("puts a transcript in the box, editable, and marks it as spoken", async () => {
    socket.isConnected = true;
    const user = userEvent.setup();
    render(<AttemptDefence attemptId="att-1" onComplete={vi.fn()} />);
    await screen.findByText(/You used a dict for/);

    // The socket reports a final transcript for the question being answered.
    act(() => socket.onQuestionEnded?.("defence-0-0", "a list would make it linear"));

    const box = await screen.findByTestId("defence-answer");
    await waitFor(() => expect(box).toHaveValue("a list would make it linear"));

    // And it is theirs to correct before it is graded.
    await user.type(box, " in the worst case");
    await user.click(screen.getByTestId("defence-next"));
    await user.click(screen.getByTestId("defence-finish"));

    await waitFor(() => expect(submitDefence).toHaveBeenCalled());
    const [, answers] = submitDefence.mock.calls[0];
    expect(answers[0]).toEqual({
      item: 0,
      index: 0,
      answer: "a list would make it linear in the worst case",
      channel: "spoken",
    });
  });

  it("files a transcript under the question it was spoken for", async () => {
    socket.isConnected = true;
    render(<AttemptDefence attemptId="att-1" onComplete={vi.fn()} />);
    await screen.findByText(/You used a dict for/);

    // A transcript arriving for the SECOND question while the first is on
    // screen must not land in the first question's box.
    act(() => socket.onQuestionEnded?.("defence-0-1", "an empty list comes back"));

    await waitFor(() => expect(screen.getByTestId("defence-answer")).toHaveValue(""));
  });

  it("ends silently when there is nothing substantial to defend", async () => {
    const onComplete = vi.fn();
    startDefence.mockResolvedValue({ status: "not_applicable", questions: [] });
    const { container } = render(
      <AttemptDefence attemptId="att-1" onComplete={onComplete} />,
    );

    await waitFor(() => expect(onComplete).toHaveBeenCalledWith(null));
    expect(container).toBeEmptyDOMElement();
  });

  it("says the assessment was already scored when the stage cannot run", async () => {
    const onComplete = vi.fn();
    const user = userEvent.setup();
    startDefence.mockRejectedValue({ response: { data: { detail: "Provider unavailable" } } });
    render(<AttemptDefence attemptId="att-1" onComplete={onComplete} />);

    expect(await screen.findByText(/The defence could not run/)).toBeInTheDocument();
    expect(screen.getByText(/Provider unavailable/)).toBeInTheDocument();
    // The thing that broke is not the thing they are marked on, and the
    // candidate is the one who most needs to know that.
    expect(
      screen.getByText(/submitted and scored before this stage/),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /continue/i }));
    expect(onComplete).toHaveBeenCalledWith(null);
  });

  it("records a skip as a choice and says the employer will see it", async () => {
    const onComplete = vi.fn();
    const user = userEvent.setup();
    render(<AttemptDefence attemptId="att-1" onComplete={onComplete} />);
    await screen.findByText(/You used a dict for/);

    const skip = screen.getByTestId("defence-skip");
    expect(skip).toHaveTextContent(/employer will see this was skipped/);

    await user.click(skip);
    await waitFor(() => expect(skipDefence).toHaveBeenCalledWith("att-1"));
    expect(onComplete).toHaveBeenCalledWith(null);
  });

  it("submits what is written when the window closes", async () => {
    startDefence.mockResolvedValue(pending({ seconds_remaining: 0 }));
    render(<AttemptDefence attemptId="att-1" onComplete={vi.fn()} />);

    await waitFor(() => expect(submitDefence).toHaveBeenCalled());
    const [, answers] = submitDefence.mock.calls[0];
    // Every asked question is sent, answered or not: the server grades the
    // plan, so a missing entry would be indistinguishable from a blank.
    expect(answers).toHaveLength(2);
  });

  it("says when the questions are generic rather than written from their code", async () => {
    startDefence.mockResolvedValue(pending({ used_fallback_questions: true }));
    render(<AttemptDefence attemptId="att-1" onComplete={vi.fn()} />);

    expect(
      await screen.findByText(/general rather than written from your code/),
    ).toBeInTheDocument();
  });
});
