/**
 * In-IDE assistant panel tests.
 * Location: frontend/src/components/AiAssistant.test.tsx
 *
 * The chat panel is not the product; HackerRank and CodeSignal both ship
 * one. What makes it a measurement here is that the use is recorded and the
 * candidate is then asked to account for what the agent wrote, graded
 * against the actual source.
 *
 * So the cases below are mostly about honesty rather than chat mechanics:
 *
 *   * the recording notice is always on screen, not a banner shown once.
 *     Someone choosing agent mode is making a trade, and can only make it
 *     if the terms are in front of them at the moment of choosing;
 *   * a redaction is explained and names the mode that would have written
 *     the code. Silently returning less than the model produced reads as
 *     the assistant being broken, and costs the candidate their clock;
 *   * a turn that could not be logged says so. A recruiter-visible record
 *     with silent gaps is worse than no record;
 *   * the editor's current contents travel with the question, or the
 *     assistant is answering about code it cannot see.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AiAssistant from "./AiAssistant";

const askAssistant = vi.fn();
const getAssistModes = vi.fn();

vi.mock("../api/assist", () => ({
  askAssistant: (...a: unknown[]) => askAssistant(...a),
  getAssistModes: (...a: unknown[]) => getAssistModes(...a),
}));

const MODES = [
  { key: "ask", label: "Ask", description: "Explains syntax and errors. Will not write your solution.", writes_code: false },
  { key: "plan", label: "Plan", description: "Talks through approaches. Will not write code.", writes_code: false },
  { key: "agent", label: "Agent", description: "Writes code for you. Recorded, and you will be asked to explain it.", writes_code: true },
];

/**
 * Written once and used on both sides.
 *
 * A JSX attribute string does not process escapes, so `code="...\n..."` hands
 * the component a literal backslash-n while the same text in a TS string
 * literal is a real newline. The comparison then fails for a reason that has
 * nothing to do with the code under test.
 */
const EDITOR_CODE = "def two_sum(nums, target):\n    pass";

function renderPanel(props: Partial<React.ComponentProps<typeof AiAssistant>> = {}) {
  return render(
    <AiAssistant
      sessionId="s-1"
      questionId="q-oa-1"
      code={EDITOR_CODE}
      language="python"
      problemStatement="Find two numbers that sum to a target."
      {...props}
    />,
  );
}

const input = () => screen.getByLabelText(/message the assistant/i);
const sendButton = () => screen.getByRole("button", { name: /send/i });

beforeEach(() => {
  vi.clearAllMocks();
  getAssistModes.mockResolvedValue({ modes: MODES, default: "ask" });
  askAssistant.mockResolvedValue({
    reply: "A dict gives constant-time lookups.",
    mode: "ask",
    redacted: false,
    turn: 1,
    recorded: true,
  });
});

describe("the modes", () => {
  it("offers all three, starting on the most restrictive", async () => {
    renderPanel();
    await waitFor(() => expect(screen.getByRole("radio", { name: "Ask" })).toBeInTheDocument());
    expect(screen.getByRole("radio", { name: "Ask" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Plan" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Agent" })).toBeInTheDocument();
  });

  it("says what the selected mode will and will not do", async () => {
    const user = userEvent.setup();
    renderPanel();
    await waitFor(() => expect(screen.getByText(/will not write your solution/i)).toBeInTheDocument());

    await user.click(screen.getByRole("radio", { name: "Agent" }));
    expect(screen.getByText(/writes code for you/i)).toBeInTheDocument();
  });

  it("still works when the mode list cannot be fetched", async () => {
    // A failed fetch costs the exact wording, not the feature.
    getAssistModes.mockRejectedValue(new Error("offline"));
    renderPanel();
    expect(await screen.findByRole("radio", { name: "Ask" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Agent" })).toBeInTheDocument();
  });

  it("sends the selected mode", async () => {
    const user = userEvent.setup();
    renderPanel();
    await waitFor(() => expect(screen.getByRole("radio", { name: "Agent" })).toBeInTheDocument());

    await user.click(screen.getByRole("radio", { name: "Agent" }));
    await user.type(input(), "write it");
    await user.click(sendButton());

    await waitFor(() => expect(askAssistant).toHaveBeenCalled());
    expect(askAssistant.mock.calls[0][0]).toMatchObject({ mode: "agent" });
  });
});

describe("the recording notice", () => {
  it("is on screen before anything is sent", async () => {
    renderPanel();
    const notice = await screen.findByTestId("assist-recording-notice");
    expect(notice).toHaveTextContent(/recorded and shown to whoever reviews/i);
  });

  it("stays on screen after a reply, rather than being shown once", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "what is a dict?");
    await user.click(sendButton());
    await screen.findByText("A dict gives constant-time lookups.");

    // A term someone was told once and cannot see afterwards is a trap.
    expect(screen.getByTestId("assist-recording-notice")).toBeInTheDocument();
  });

  it("warns in agent mode that the code will have to be explained", async () => {
    const user = userEvent.setup();
    renderPanel();
    await waitFor(() => expect(screen.getByRole("radio", { name: "Agent" })).toBeInTheDocument());

    await user.click(screen.getByRole("radio", { name: "Agent" }));
    expect(screen.getByTestId("assist-recording-notice")).toHaveTextContent(
      /asked to explain what it writes/i,
    );
  });

  it("says nothing about explaining in a mode that writes no code", async () => {
    renderPanel();
    const notice = await screen.findByTestId("assist-recording-notice");
    expect(notice).not.toHaveTextContent(/asked to explain what it writes/i);
  });
});

describe("sending a message", () => {
  it("carries the editor contents and the problem", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "why is this slow?");
    await user.click(sendButton());

    await waitFor(() => expect(askAssistant).toHaveBeenCalled());
    // Without the code the assistant is answering about something it cannot
    // see, which is a different and much worse product.
    expect(askAssistant.mock.calls[0][0]).toMatchObject({
      session_id: "s-1",
      question_id: "q-oa-1",
      message: "why is this slow?",
      code: EDITOR_CODE,
      language: "python",
      problem_statement: "Find two numbers that sum to a target.",
    });
  });

  it("shows both sides of the exchange", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "what is a dict?");
    await user.click(sendButton());

    const log = await screen.findByTestId("assist-log");
    expect(within(log).getByText("what is a dict?")).toBeInTheDocument();
    expect(await within(log).findByText("A dict gives constant-time lookups.")).toBeInTheDocument();
  });

  it("clears the box so the next question starts empty", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "what is a dict?");
    await user.click(sendButton());
    await waitFor(() => expect(input()).toHaveValue(""));
  });

  it("will not send an empty or whitespace message", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    expect(sendButton()).toBeDisabled();
    await user.type(input(), "   ");
    expect(sendButton()).toBeDisabled();
    expect(askAssistant).not.toHaveBeenCalled();
  });

  it("sends on Enter", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "what is a dict?{Enter}");
    await waitFor(() => expect(askAssistant).toHaveBeenCalledTimes(1));
  });

  it("reports a failure instead of swallowing it", async () => {
    const user = userEvent.setup();
    askAssistant.mockRejectedValue({ response: { data: { detail: "The server is busy." } } });
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "hello");
    await user.click(sendButton());
    expect(await screen.findByText("The server is busy.")).toBeInTheDocument();
  });
});

describe("honesty about what happened", () => {
  it("explains a redaction and names the mode that would have written code", async () => {
    // Returning less than the model produced, silently, reads as the
    // assistant being broken; the candidate burns their clock rephrasing.
    const user = userEvent.setup();
    askAssistant.mockResolvedValue({
      reply: "Here is the idea. [A code block was removed.]",
      mode: "ask",
      redacted: true,
      turn: 1,
      recorded: true,
    });
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "just write it");
    await user.click(sendButton());

    expect(await screen.findByText(/code was removed because ask mode does not write solutions/i))
      .toBeInTheDocument();
  });

  it("says when a turn could not be recorded", async () => {
    // A recruiter-visible record with silent gaps is worse than no record.
    const user = userEvent.setup();
    askAssistant.mockResolvedValue({
      reply: "Sure.",
      mode: "ask",
      redacted: false,
      turn: 1,
      recorded: false,
    });
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "hello");
    await user.click(sendButton());

    expect(await screen.findByText(/could not be added to the record/i)).toBeInTheDocument();
  });

  it("stays quiet when the turn was recorded normally", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("assist-recording-notice");

    await user.type(input(), "hello");
    await user.click(sendButton());
    await screen.findByText("A dict gives constant-time lookups.");

    expect(screen.queryByText(/could not be added to the record/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/code was removed/i)).not.toBeInTheDocument();
  });
});
