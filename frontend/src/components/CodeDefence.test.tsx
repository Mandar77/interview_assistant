/**
 * CodeDefence behaviour tests.
 * Location: frontend/src/components/CodeDefence.test.tsx
 *
 * The feature: write the solution however you like, AI included, then answer
 * questions generated from the code you actually submitted. Those questions
 * cannot be prepared for, which is what makes the exercise measure
 * comprehension rather than recall.
 *
 * What has to hold:
 *
 *   * the transcriber is opened before recording and CLOSED after. Leaving a
 *     question open means the session waits for a transcript that never
 *     arrives and the engines score silence -- a silent, total failure of
 *     the thing being measured;
 *   * `looking_for` appears only AFTER an answer. Before it, it is the
 *     answer; after it, it is the feedback;
 *   * fallback questions are labelled, so nobody believes a generic prompt
 *     was drawn from their code;
 *   * a disconnected transcriber blocks recording rather than silently
 *     recording nothing.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CodeDefence, { defenceAnswerId, ownerQuestionId } from "./CodeDefence";

const getDefenceQuestions = vi.fn();
vi.mock("../api/config", () => ({
  getDefenceQuestions: (...a: unknown[]) => getDefenceQuestions(...a),
}));

const onStartQuestion = vi.fn();
const onEndQuestion = vi.fn();
const onComplete = vi.fn();

const CODE = "def two_sum(nums, target):\n    seen = {}\n    return []";

function questions(n = 2, over: Record<string, unknown> = {}) {
  return Array.from({ length: n }, (_, i) => ({
    question: `Why did you choose a dict for seen? (${i + 1})`,
    focus: "design_choice",
    looking_for: `Mentions the lookup cost. (${i + 1})`,
    is_fallback: false,
    ...over,
  }));
}

function renderDefence(props: Partial<React.ComponentProps<typeof CodeDefence>> = {}) {
  return render(
    <CodeDefence
      questionId="q-oa-1"
      code={CODE}
      language="python"
      problemStatement="Find two numbers that sum to a target."
      connected
      onStartQuestion={onStartQuestion}
      onEndQuestion={onEndQuestion}
      onComplete={onComplete}
      {...props}
    />,
  );
}

const beginButton = () => screen.getByRole("button", { name: /defend this solution/i });
const answerButton = () => screen.getByRole("button", { name: /answer|recording/i });
const doneButton = () => screen.getByRole("button", { name: /^done$/i });

beforeEach(() => {
  vi.clearAllMocks();
  getDefenceQuestions.mockResolvedValue({ questions: questions(2), used_fallback: false });
});

describe("the answer id", () => {
  // This is the link that lets the results page find the code a defence
  // answer explains. Break it and grading silently falls back to judging
  // whether the explanation sounds plausible -- which is exactly what the
  // grounding dimension exists to stop.
  it("round-trips the owning question", () => {
    expect(ownerQuestionId(defenceAnswerId("q-oa-1", 0))).toBe("q-oa-1");
    expect(ownerQuestionId(defenceAnswerId("abc-123-def", 2))).toBe("abc-123-def");
  });

  it("distinguishes answers to the same question", () => {
    expect(defenceAnswerId("q1", 0)).not.toBe(defenceAnswerId("q1", 1));
  });

  it("returns null for anything that is not a defence answer", () => {
    // Ordinary interview answers go through the same code path, and must
    // not be handed some other question's code to be graded against.
    expect(ownerQuestionId("q-oa-1")).toBeNull();
    expect(ownerQuestionId("")).toBeNull();
    expect(ownerQuestionId("defence-0")).toBeNull(); // the old, lossy format
  });

  it("refuses an id it cannot parse unambiguously", () => {
    // A question id containing the separator would split further, and the
    // id we reconstructed could match a different question. Returning null
    // grades the answer without code, which is merely weaker -- attaching
    // the WRONG code would accuse someone of contradicting a solution that
    // was never theirs.
    expect(ownerQuestionId("defence::a::b::2")).toBeNull();
    expect(ownerQuestionId("defence::")).toBeNull();
    expect(ownerQuestionId("defence::::0")).toBeNull();
  });
});

describe("starting", () => {
  it("explains that using an AI is allowed", async () => {
    renderDefence();
    // The premise of the exercise. If a candidate thinks AI use is being
    // policed they will answer defensively and the signal is lost.
    expect(screen.getByText(/does not matter whether you used an AI/i)).toBeInTheDocument();
  });

  it("will not start with no code", async () => {
    renderDefence({ code: "   " });
    expect(beginButton()).toBeDisabled();
    expect(screen.getByText(/write some code first/i)).toBeInTheDocument();
  });

  it("sends the code and the problem to the generator", async () => {
    const user = userEvent.setup();
    renderDefence();
    await user.click(beginButton());

    await waitFor(() => expect(getDefenceQuestions).toHaveBeenCalled());
    expect(getDefenceQuestions).toHaveBeenCalledWith({
      code: CODE,
      language: "python",
      problem_statement: "Find two numbers that sum to a target.",
      num_questions: 3,
    });
  });

  it("shows the first question once they arrive", async () => {
    const user = userEvent.setup();
    renderDefence();
    await user.click(beginButton());

    expect(await screen.findByText(/Why did you choose a dict for seen\? \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("1 of 2")).toBeInTheDocument();
    expect(screen.getByText("Design choice")).toBeInTheDocument();
  });

  it("offers a retry when the request does not land", async () => {
    const user = userEvent.setup();
    getDefenceQuestions.mockRejectedValue({ response: { data: { detail: "Server is busy." } } });
    renderDefence();
    await user.click(beginButton());

    expect(await screen.findByText("Server is busy.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(getDefenceQuestions).toHaveBeenCalledTimes(2);
  });
});

describe("answering", () => {
  async function begin(user: ReturnType<typeof userEvent.setup>) {
    renderDefence();
    await user.click(beginButton());
    await screen.findByText(/\(1\)/);
  }

  it("opens the question on the transcriber with its own id", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(answerButton());

    // Its own id, so the transcript lands in the session payload beside
    // every other answer and is graded by the same engines.
    expect(onStartQuestion).toHaveBeenCalledWith(
      "defence::q-oa-1::0",
      "Why did you choose a dict for seen? (1)",
    );
  });

  it("closes it again when they finish", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(answerButton());
    await user.click(doneButton());

    // Leaving it open means the session waits for a transcript that never
    // arrives and the engines score silence.
    expect(onEndQuestion).toHaveBeenCalledTimes(1);
  });

  it("will not record while the transcriber is disconnected", async () => {
    const user = userEvent.setup();
    getDefenceQuestions.mockResolvedValue({ questions: questions(2), used_fallback: false });
    render(
      <CodeDefence
        questionId="q-oa-1"
        code={CODE}
        language="python"
        connected={false}
        onStartQuestion={onStartQuestion}
        onEndQuestion={onEndQuestion}
      />,
    );
    await user.click(beginButton());
    await screen.findByText(/\(1\)/);

    expect(answerButton()).toBeDisabled();
    expect(screen.getByText(/isn't connected/i)).toBeInTheDocument();
    await user.click(answerButton());
    expect(onStartQuestion).not.toHaveBeenCalled();
  });

  it("hides what a good answer covers until the answer is given", async () => {
    const user = userEvent.setup();
    await begin(user);
    // Before the answer, this IS the answer.
    expect(screen.queryByText(/Mentions the lookup cost/)).not.toBeInTheDocument();

    await user.click(answerButton());
    await user.click(doneButton());

    expect(await screen.findByText(/Mentions the lookup cost\. \(1\)/)).toBeInTheDocument();
  });

  it("moves to the next question", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(answerButton());
    await user.click(doneButton());
    await user.click(await screen.findByRole("button", { name: /next question/i }));

    expect(screen.getByText(/Why did you choose a dict for seen\? \(2\)/)).toBeInTheDocument();
    expect(screen.getByText("2 of 2")).toBeInTheDocument();
  });

  it("reports completion after the last one", async () => {
    const user = userEvent.setup();
    await begin(user);

    await user.click(answerButton());
    await user.click(doneButton());
    await user.click(await screen.findByRole("button", { name: /next question/i }));

    await user.click(answerButton());
    await user.click(doneButton());
    await user.click(await screen.findByRole("button", { name: /finish defence/i }));

    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onEndQuestion).toHaveBeenCalledTimes(2);
  });

  it("will not re-record a question already answered", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(answerButton());
    await user.click(doneButton());

    expect(screen.getByRole("button", { name: /answered/i })).toBeDisabled();
    expect(onStartQuestion).toHaveBeenCalledTimes(1);
  });
});

describe("when the questions are not tailored", () => {
  it("says so, rather than passing generic prompts off as personalised", async () => {
    // Practising against a canned question while believing it was drawn from
    // your code is the silent failure worth preventing.
    const user = userEvent.setup();
    getDefenceQuestions.mockResolvedValue({
      questions: questions(2, { is_fallback: true }),
      used_fallback: true,
    });
    renderDefence();
    await user.click(beginButton());

    expect(await screen.findByText(/general questions, not ones drawn from your code/i)).toBeInTheDocument();
  });

  it("stays quiet when they were tailored", async () => {
    const user = userEvent.setup();
    renderDefence();
    await user.click(beginButton());
    await screen.findByText(/\(1\)/);

    expect(screen.queryByText(/general questions/i)).not.toBeInTheDocument();
  });
});

describe("leaving mid-answer", () => {
  it("closes the open question on unmount", async () => {
    const user = userEvent.setup();
    const { unmount } = renderDefence();
    await user.click(beginButton());
    await screen.findByText(/\(1\)/);
    await user.click(answerButton());

    unmount();
    // Otherwise the session is left waiting for a transcript forever.
    expect(onEndQuestion).toHaveBeenCalled();
  });

  it("does not close one that was never opened", async () => {
    const user = userEvent.setup();
    const { unmount } = renderDefence();
    await user.click(beginButton());
    await screen.findByText(/\(1\)/);

    unmount();
    expect(onEndQuestion).not.toHaveBeenCalled();
  });
});
