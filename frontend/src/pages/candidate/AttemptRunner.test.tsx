/**
 * AttemptRunner timing and autosave tests.
 * Location: frontend/src/pages/candidate/AttemptRunner.test.tsx
 *
 * Before this screen had a clock or a snapshot, two things were true: an
 * assessment had no time limit a candidate could not ignore, and everything
 * they typed lived in React state alone, so a refresh lost it all.
 *
 * Fixing one without the other would have been worse than fixing neither. A
 * deadline with no autosave destroys the work of anyone who runs out of time.
 * So the cases below are mostly about the join:
 *
 *   * the countdown comes from the server's clock, not the device's, because
 *     a laptop set a day fast must not show a wrong number -- and a laptop
 *     set back must not win anything;
 *   * restored answers come back into the right inputs;
 *   * at zero the snapshot is flushed BEFORE the submit, or the last few
 *     seconds of writing are lost at the worst possible moment;
 *   * a failed save says so, because a safety net nobody knows has gone is
 *     worse than no safety net.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AttemptRunner from "./AttemptRunner";

const startAttempt = vi.fn();
const autosave = vi.fn();
const submit = vi.fn();
const logEvent = vi.fn();
const startDefence = vi.fn();
const submitDefence = vi.fn();
const skipDefence = vi.fn();

vi.mock("../../api/platform", () => ({
  workspaceApi: {
    startAttempt: (...a: unknown[]) => startAttempt(...a),
    autosave: (...a: unknown[]) => autosave(...a),
    submit: (...a: unknown[]) => submit(...a),
    logEvent: (...a: unknown[]) => logEvent(...a),
    startDefence: (...a: unknown[]) => startDefence(...a),
    submitDefence: (...a: unknown[]) => submitDefence(...a),
    skipDefence: (...a: unknown[]) => skipDefence(...a),
  },
}));

// The defence stage opens a speech socket on mount. Unmocked it reaches a
// real WebSocket and the suite tests jsdom's networking rather than this
// screen.
vi.mock("../../hooks/useSpeechWebSocket", () => ({
  useSpeechWebSocket: () => ({
    isConnected: false,
    currentQuestionId: null,
    sendAudioChunk: vi.fn(),
    startQuestion: vi.fn(),
    endQuestion: vi.fn(),
    endSession: vi.fn(),
    ping: vi.fn(),
  }),
}));

// The submitted screen asks what the employer will be told about the
// candidate's assistant use. Unmocked this reaches a real axios instance and
// the suite spends its time retrying XHRs against nothing.
const getAttemptAttribution = vi.fn();
vi.mock("../../api/assist", () => ({
  getAttemptAttribution: (...a: unknown[]) => getAttemptAttribution(...a),
}));

// Monaco is a ~5 MB editor that paints to a canvas and measures real fonts.
// jsdom has neither, and this file is about what the runner does with an
// answer, not about how the editor renders one. The stand-in keeps the same
// contract -- seeded from initialCode, reports every change -- so the
// restore, autosave and submit assertions below still mean what they say.
vi.mock("../../components/CodeEditor", () => ({
  default: ({
    initialCode,
    onChange,
  }: {
    initialCode?: string;
    onChange?: (code: string) => void;
  }) => (
    <textarea
      data-testid="code-editor"
      value={initialCode ?? ""}
      onChange={(e) => onChange?.(e.target.value)}
    />
  ),
}));

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate, useParams: () => ({ assignmentId: "as1" }) };
});

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "u1", username: "dana" }, logout: vi.fn() }),
}));

const ASSESSMENT = {
  id: "a1",
  title: "Backend Screen",
  sections: [
    {
      id: "s1",
      title: "S",
      questions: [
        { id: "q1", type: "video_answer", prompt: "Describe a hard bug.", expected_duration_mins: 10 },
        { id: "q2", type: "coding", prompt: "Reverse a list.", expected_duration_mins: 20 },
      ],
    },
  ],
  permissions: {},
  setup_guides: [],
};

function startResponse(over: Record<string, unknown> = {}) {
  const now = new Date();
  return {
    attempt_id: "at1",
    assessment: ASSESSMENT,
    deadline: new Date(now.getTime() + 30 * 60_000).toISOString(),
    server_now: now.toISOString(),
    seconds_remaining: 1800,
    resumed: false,
    restored_answers: [],
    ...over,
  };
}

/** Click through the pre-start gate and wait for the runner. */
async function begin(user: ReturnType<typeof userEvent.setup>) {
  render(<AttemptRunner />);
  await user.click(screen.getByRole("button", { name: /begin assessment/i }));
  await screen.findByText("Describe a hard bug.");
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.useRealTimers();
  startAttempt.mockResolvedValue(startResponse());
  autosave.mockResolvedValue({ saved_at: new Date().toISOString(), server_now: new Date().toISOString(), seconds_remaining: 1799 });
  submit.mockResolvedValue({ attempt_id: "at1", overall_score: 72, expired: false });
  // No defence by default: most tests here are about the clock and the
  // snapshot, and the assessments they use do not ask for one.
  startDefence.mockResolvedValue({ status: "not_applicable", questions: [] });
  submitDefence.mockResolvedValue({
    status: "completed", defence_score: 70, grounding_score: 80,
    asked: 1, answered: 1, late: false, results: [],
  });
  skipDefence.mockResolvedValue({ status: "skipped" });
  // Most tests here are not about the assistant. "Not offered" is the
  // default so the submitted screen renders nothing extra, which is what
  // the assessments in this file actually permit.
  getAttemptAttribution.mockResolvedValue({
    available: false, used: false, total_turns: 0, overall_agent_share: null,
    notable: false, by_mode: {}, redactions: 0, per_question: [],
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("the countdown", () => {
  it("shows the time left", async () => {
    const user = userEvent.setup();
    await begin(user);
    // 30 minutes, give or take the tick that has already fired.
    await waitFor(() =>
      expect(screen.getByTestId("time-remaining").textContent).toMatch(/^(30:00|29:5\d)$/),
    );
  });

  it("uses the server clock, not the device's", async () => {
    // A laptop an hour fast. Rendering from Date.now() alone would show
    // -30 minutes; the server's own `server_now` is what anchors it.
    const serverNow = new Date();
    const deviceSkewMs = 60 * 60_000;
    vi.setSystemTime(new Date(serverNow.getTime() + deviceSkewMs));
    startAttempt.mockResolvedValue(
      startResponse({
        server_now: serverNow.toISOString(),
        deadline: new Date(serverNow.getTime() + 30 * 60_000).toISOString(),
      }),
    );

    const user = userEvent.setup();
    await begin(user);
    await waitFor(() =>
      expect(screen.getByTestId("time-remaining").textContent).toMatch(/^(30:00|29:5\d)$/),
    );
  });

  it("turns urgent in the last two minutes", async () => {
    const now = new Date();
    startAttempt.mockResolvedValue(
      startResponse({
        server_now: now.toISOString(),
        deadline: new Date(now.getTime() + 90_000).toISOString(),
      }),
    );
    const user = userEvent.setup();
    await begin(user);
    await waitFor(() =>
      expect(screen.getByTestId("time-remaining").className).toMatch(/--error/),
    );
  });

  it("shows no clock at all when the attempt has no deadline", async () => {
    startAttempt.mockResolvedValue(startResponse({ deadline: null, seconds_remaining: null }));
    const user = userEvent.setup();
    await begin(user);
    expect(screen.queryByTestId("time-remaining")).not.toBeInTheDocument();
  });

  it("shows no clock rather than 0:00 when the deadline is unreadable", async () => {
    // Drawing 0:00 over a live attempt would panic someone for no reason;
    // the server still enforces the real deadline either way.
    startAttempt.mockResolvedValue(startResponse({ deadline: "not-a-date" }));
    const user = userEvent.setup();
    await begin(user);
    expect(screen.queryByTestId("time-remaining")).not.toBeInTheDocument();
  });
});

describe("resuming", () => {
  it("puts restored answers back into the right inputs", async () => {
    startAttempt.mockResolvedValue(
      startResponse({
        resumed: true,
        restored_answers: [
          { question_id: "q1", type: "video_answer", transcript: "a deadlock in the job queue" },
          { question_id: "q2", type: "coding", code: "def rev(xs): return xs[::-1]" },
        ],
      }),
    );
    const user = userEvent.setup();
    await begin(user);

    const boxes = screen.getAllByRole("textbox");
    expect(boxes[0]).toHaveValue("a deadlock in the job queue");
    expect(boxes[1]).toHaveValue("def rev(xs): return xs[::-1]");
  });

  it("says the clock kept running, so the short countdown is not a bug", async () => {
    startAttempt.mockResolvedValue(startResponse({ resumed: true }));
    const user = userEvent.setup();
    await begin(user);
    expect(screen.getByRole("status")).toHaveTextContent(/clock kept running/i);
  });

  it("says nothing on a first start", async () => {
    const user = userEvent.setup();
    await begin(user);
    expect(screen.queryByText(/picked up where you left off/i)).not.toBeInTheDocument();
  });
});

describe("a system design question", () => {
  /**
   * These used to render the same five-row box as everything else, captioned
   * "Type your answer…", which tells a candidate nothing about an answer that
   * is graded on architecture, scalability reasoning and trade-offs — and
   * scores 0-19 when none of that reasoning is present.
   *
   * There is a DiagramCanvas in this codebase and it is deliberately not used
   * here: it is a cross-origin excalidraw.com iframe that cannot read its own
   * pixels, the grader scores the written answer rather than a picture, and a
   * third-party collaborative board inside a proctored attempt is somewhere
   * to paste a prepared design.
   */
  function designAssessment() {
    return startResponse({
      assessment: {
        ...ASSESSMENT,
        sections: [
          {
            ...ASSESSMENT.sections[0],
            questions: [
              {
                id: "q1",
                type: "system_design",
                prompt: "Design a URL shortener.",
                expected_duration_mins: 20,
              },
            ],
          },
        ],
      },
    });
  }

  /** The shared begin() waits on the default fixture's prompt, not this one. */
  async function beginDesign(user: ReturnType<typeof userEvent.setup>) {
    render(<AttemptRunner />);
    await user.click(screen.getByRole("button", { name: /begin assessment/i }));
    await screen.findByText("Design a URL shortener.");
  }

  it("says what the answer is actually graded on", async () => {
    startAttempt.mockResolvedValue(designAssessment());
    const user = userEvent.setup();
    await beginDesign(user);

    expect(screen.getByText(/architecture quality, scalability reasoning/i)).toBeInTheDocument();
    expect(screen.getByText(/say why as well as what/i)).toBeInTheDocument();
  });

  it("gives it room to write rather than five rows", async () => {
    startAttempt.mockResolvedValue(designAssessment());
    const user = userEvent.setup();
    await beginDesign(user);

    const box = screen.getByRole("textbox");
    expect(Number(box.getAttribute("rows"))).toBeGreaterThan(5);
  });

  it("does not embed the diagram canvas in a proctored attempt", async () => {
    startAttempt.mockResolvedValue(designAssessment());
    const user = userEvent.setup();
    await beginDesign(user);

    // Asserting the absence on purpose: the canvas is an external iframe and
    // putting one here would be both ungraded and an integrity hole.
    expect(document.querySelector("iframe")).toBeNull();
    expect(screen.queryByTestId("canvas")).not.toBeInTheDocument();
  });

  it("still submits what was typed", async () => {
    startAttempt.mockResolvedValue(designAssessment());
    submit.mockResolvedValue({ overall_score: 50 });
    const user = userEvent.setup();
    await beginDesign(user);

    await user.type(screen.getByRole("textbox"), "Two services behind a cache.");
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(submit.mock.calls[0][1]).toContainEqual(
      expect.objectContaining({
        question_id: "q1",
        type: "system_design",
        transcript: "Two services behind a cache.",
      }),
    );
  });
});

describe("the code a candidate starts from", () => {
  /** The same assessment, with the coding question carrying starter code. */
  function withStarter(over: Record<string, unknown> = {}) {
    return startResponse({
      assessment: {
        ...ASSESSMENT,
        sections: [
          {
            ...ASSESSMENT.sections[0],
            questions: [
              ASSESSMENT.sections[0].questions[0],
              {
                ...ASSESSMENT.sections[0].questions[1],
                starter_code: { python: "def rev(xs):\n    pass\n" },
              },
            ],
          },
        ],
      },
      ...over,
    });
  }

  it("puts the question's starter code in the editor", async () => {
    startAttempt.mockResolvedValue(withStarter());
    const user = userEvent.setup();
    await begin(user);
    expect(screen.getByTestId("code-editor")).toHaveValue("def rev(xs):\n    pass\n");
  });

  it("submits the starter code untouched if the candidate never edits it", async () => {
    startAttempt.mockResolvedValue(withStarter());
    submit.mockResolvedValue({ overall_score: 50 });
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(submit.mock.calls[0][1]).toContainEqual({
      question_id: "q2",
      type: "coding",
      code: "def rev(xs):\n    pass\n",
      language: "python",
    });
  });

  it("never overwrites work the candidate already has", async () => {
    startAttempt.mockResolvedValue(
      withStarter({
        resumed: true,
        restored_answers: [{ question_id: "q2", type: "coding", code: "def rev(xs): return xs" }],
      }),
    );
    const user = userEvent.setup();
    await begin(user);
    expect(screen.getByTestId("code-editor")).toHaveValue("def rev(xs): return xs");
  });

  it("leaves a scaffold the candidate deleted deleted", async () => {
    // An empty snapshot is a decision, not an absence. Reseeding here would
    // put back something someone cleared on purpose, on every reload.
    startAttempt.mockResolvedValue(
      withStarter({
        resumed: true,
        restored_answers: [{ question_id: "q2", type: "coding", code: "" }],
      }),
    );
    const user = userEvent.setup();
    await begin(user);
    expect(screen.getByTestId("code-editor")).toHaveValue("");
  });

  it("submits the question's own language, not a hardcoded one", async () => {
    startAttempt.mockResolvedValue(
      startResponse({
        assessment: {
          ...ASSESSMENT,
          sections: [
            {
              ...ASSESSMENT.sections[0],
              questions: [
                ASSESSMENT.sections[0].questions[0],
                {
                  ...ASSESSMENT.sections[0].questions[1],
                  starter_code: { java: "class S {}" },
                },
              ],
            },
          ],
        },
      }),
    );
    submit.mockResolvedValue({ overall_score: 50 });
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(submit.mock.calls[0][1]).toContainEqual({
      question_id: "q2",
      type: "coding",
      code: "class S {}",
      language: "java",
    });
  });
});

describe("autosaving", () => {
  it("snapshots after typing stops, not on every keystroke", async () => {
    // Real timers on purpose. Fake ones would have to be installed before
    // userEvent.setup and then hand-advanced through the whole start
    // sequence, which tests the harness more than the debounce. The real
    // five-second wait is the slowest thing in this file and still cheap.
    const user = userEvent.setup();
    await begin(user);

    await user.type(screen.getAllByRole("textbox")[0], "hello");
    // A request per character would fill a 500 MB free-tier database with
    // revisions of the same paragraph.
    expect(autosave).not.toHaveBeenCalled();

    await waitFor(() => expect(autosave).toHaveBeenCalledTimes(1), { timeout: 8000 });

    const [attemptId, payload] = autosave.mock.calls[0];
    expect(attemptId).toBe("at1");
    expect(payload).toEqual([
      { question_id: "q1", type: "video_answer", transcript: "hello" },
      { question_id: "q2", type: "coding", code: "", language: "python" },
    ]);
  }, 15000);

  it("reports a failed save instead of claiming it saved", async () => {
    // A safety net nobody knows has gone is worse than no safety net.
    // Offline means both calls fail, which keeps the runner on screen so the
    // indicator can be read.
    autosave.mockRejectedValue(new Error("offline"));
    submit.mockRejectedValue({ response: { data: { detail: "Submission failed." } } });

    const user = userEvent.setup();
    await begin(user);
    await user.type(screen.getAllByRole("textbox")[0], "x");
    // Submitting flushes the pending snapshot straight away, so this does not
    // wait out the debounce.
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveTextContent(/not saved/i),
    );
  });

  it("flushes before submitting, so the snapshot matches the screen", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.type(screen.getAllByRole("textbox")[0], "final");
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(autosave).toHaveBeenCalled();
    // If the submit had failed, the autosave is what the server would score
    // when the window closed, so it has to be current.
    const savedPayload = autosave.mock.calls.at(-1)?.[1];
    expect(savedPayload[0].transcript).toBe("final");
  });
});

describe("running out of time", () => {
  it("saves and then submits when the clock hits zero", async () => {
    const now = new Date();
    startAttempt.mockResolvedValue(
      startResponse({
        server_now: now.toISOString(),
        deadline: new Date(now.getTime() + 2000).toISOString(),
      }),
    );
    submit.mockResolvedValue({ attempt_id: "at1", overall_score: 40, expired: true });

    const user = userEvent.setup();
    await begin(user);

    await waitFor(() => expect(submit).toHaveBeenCalled(), { timeout: 5000 });
    // Order matters: submitting first would lose up to five seconds of
    // writing at the exact moment it is least recoverable.
    expect(autosave).toHaveBeenCalled();
    expect(autosave.mock.invocationCallOrder[0]).toBeLessThan(submit.mock.invocationCallOrder[0]);
  });

  it("tells the candidate their saved work was submitted for them", async () => {
    const now = new Date();
    startAttempt.mockResolvedValue(
      startResponse({
        server_now: now.toISOString(),
        deadline: new Date(now.getTime() + 2000).toISOString(),
      }),
    );
    submit.mockResolvedValue({ attempt_id: "at1", overall_score: 40, expired: true });

    const user = userEvent.setup();
    await begin(user);

    expect(await screen.findByText("Time's up", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText(/last saved answers were submitted for you/i)).toBeInTheDocument();
  });

  it("submits only once, not once per tick", async () => {
    const now = new Date();
    startAttempt.mockResolvedValue(
      startResponse({
        server_now: now.toISOString(),
        deadline: new Date(now.getTime() + 1000).toISOString(),
      }),
    );
    submit.mockResolvedValue({ attempt_id: "at1", overall_score: 40, expired: true });

    const user = userEvent.setup();
    await begin(user);
    await waitFor(() => expect(submit).toHaveBeenCalled(), { timeout: 5000 });

    await new Promise((r) => setTimeout(r, 2500));
    expect(submit).toHaveBeenCalledTimes(1);
  });
});

describe("a normal finish", () => {
  it("does not claim the time ran out", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    expect(await screen.findByText("Submitted")).toBeInTheDocument();
    expect(screen.queryByText("Time's up")).not.toBeInTheDocument();
  });

  it("shows the score", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    const card = await screen.findByText("Submitted");
    expect(within(card.parentElement as HTMLElement).getByText("72")).toBeInTheDocument();
  });

  it("tells the candidate what the employer will see about their assistant use", async () => {
    // The recruiter panel renders a percentage beside this candidate's
    // name. They are the only person who can account for it, so the number
    // has to reach them -- and it has to reach them here, because this is
    // the last screen of the assessment.
    getAttemptAttribution.mockResolvedValue({
      available: true,
      used: true,
      total_turns: 2,
      overall_agent_share: 0.5,
      notable: true,
      by_mode: { agent: 2 },
      redactions: 0,
      per_question: [
        {
          question_id: "q2",
          agent_share: 0.5,
          submitted_lines: 4,
          matched_lines: 2,
          agent_turns: 2,
          examples: ["seen = {}"],
        },
      ],
    });
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    expect(await screen.findByText(/50% agent/)).toBeInTheDocument();
    expect(getAttemptAttribution).toHaveBeenCalledWith("at1");
  });

  it("does not ask for attribution until the attempt is submitted", async () => {
    // Live, the percentage is a score to optimise against, and the
    // optimisation is renaming variables rather than understanding code.
    const user = userEvent.setup();
    await begin(user);
    expect(getAttemptAttribution).not.toHaveBeenCalled();
  });
});

describe("starting", () => {
  it("explains a refusal rather than hanging on the gate", async () => {
    startAttempt.mockRejectedValue({
      response: { data: { detail: "This assessment has already been submitted." } },
    });
    const user = userEvent.setup();
    render(<AttemptRunner />);
    await user.click(screen.getByRole("button", { name: /begin assessment/i }));

    expect(await screen.findByText(/already been submitted/i)).toBeInTheDocument();
  });
});

/**
 * The defence stage.
 *
 * Three pieces of shipped copy -- the builder, the AI-assisted starter
 * template and the recruiter panel -- told their readers that a candidate
 * who uses the assistant is then asked to explain the code. On this screen
 * that did not happen: the component existed and was rendered only by the
 * practice interview. These are the cases that would have caught it.
 */
describe("defending the submitted code", () => {
  it("runs the defence between submitting and seeing the score", async () => {
    submit.mockResolvedValue({
      attempt_id: "at1", overall_score: 72, expired: false, defence_required: true,
    });
    startDefence.mockResolvedValue({
      status: "pending",
      questions: [
        {
          item: 0, index: 0, question_id: "q2",
          question: "Why reverse in place rather than building a new list?",
          focus: "design_choice", is_fallback: false,
        },
      ],
      expires_at: new Date(Date.now() + 600_000).toISOString(),
      seconds_remaining: 600,
      used_fallback_questions: false,
    });

    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    expect(await screen.findByText(/Why reverse in place/)).toBeInTheDocument();
    // The score is not on screen yet. Showing it and then revealing a
    // further stage would read as a bait and switch.
    expect(screen.queryByText("72")).not.toBeInTheDocument();

    await user.type(screen.getByTestId("defence-answer"), "In place avoids the copy.");
    await user.click(screen.getByTestId("defence-finish"));

    expect(await screen.findByText(/Submitted/)).toBeInTheDocument();
    expect(screen.getByTestId("defence-outcome")).toHaveTextContent(/70\/100/);
    expect(screen.getByTestId("defence-outcome")).toHaveTextContent(
      /80\/100 for matching the code you submitted/,
    );
  });

  it("goes straight to the score when the assessment did not ask for one", async () => {
    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));

    expect(await screen.findByText("72")).toBeInTheDocument();
    expect(startDefence).not.toHaveBeenCalled();
  });

  it("shows the score anyway when the defence is skipped", async () => {
    submit.mockResolvedValue({
      attempt_id: "at1", overall_score: 72, expired: false, defence_required: true,
    });
    startDefence.mockResolvedValue({
      status: "pending",
      questions: [
        {
          item: 0, index: 0, question_id: "q2", question: "Why in place?",
          focus: "design_choice", is_fallback: false,
        },
      ],
      seconds_remaining: 600,
      used_fallback_questions: false,
    });

    const user = userEvent.setup();
    await begin(user);
    await user.click(screen.getByRole("button", { name: /submit assessment/i }));
    await screen.findByText(/Why in place/);
    await user.click(screen.getByTestId("defence-skip"));

    // Declining the defence must not cost them the result of the
    // assessment, which was scored and stored before this stage began.
    expect(await screen.findByText("72")).toBeInTheDocument();
    expect(screen.queryByTestId("defence-outcome")).not.toBeInTheDocument();
  });
});
