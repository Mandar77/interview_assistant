/**
 * InterviewRoom behaviour tests.
 * Location: frontend/src/pages/InterviewRoom.test.tsx
 *
 * This is the screen a candidate spends the whole interview inside, and the
 * only one that spends money: every mount can fire a question-generation call
 * at a model provider. The cases below are the ones that cost something real
 * when they break.
 *
 *   * **Generation failure** must send the candidate home with the job
 *     description intact and a reason they can act on. The complement of this
 *     round trip is asserted in HomePage.test.tsx, so the two together prove
 *     the whole path.
 *   * **The double-generation guard** must hold under React's double-invoked
 *     effects, or every interview costs two model calls.
 *   * **A deep link with no configuration** must bounce, not hang on a
 *     spinner that never resolves.
 *   * **The fallback banner** must appear when the backend served its canned
 *     question, so nobody practises against a generic prompt believing it was
 *     tailored to the role.
 *
 * The media components are stubbed: jsdom has no getUserMedia, no
 * MediaRecorder and no canvas, and none of them is what these tests are
 * about. The audio stub exposes the two buttons the real one does, so the
 * answer lifecycle can still be driven.
 */
import { StrictMode } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import InterviewRoom from "./InterviewRoom";

// ---------------------------------------------------------------------------
// Router
// ---------------------------------------------------------------------------
const navigate = vi.fn();
let locationState: unknown = null;

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useNavigate: () => navigate,
    useLocation: () => ({ pathname: "/interview", state: locationState, search: "", hash: "", key: "t" }),
  };
});

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------
const apiPost = vi.fn();
const apiGet = vi.fn();
// Only the axios instance is replaced. describeRequestFailure is the real one,
// because the wording it produces is exactly what these tests assert on --
// stubbing it would leave the message itself untested while still looking green.
vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    api: { post: (...a: unknown[]) => apiPost(...a), get: (...a: unknown[]) => apiGet(...a) },
  };
});

// ---------------------------------------------------------------------------
// Runtime config
//
// InterviewRoom reads this to decide whether code runs on the server or in
// the browser. Without the mock the real getRuntimeConfig calls the stubbed
// axios instance, gets undefined back and does `.then` on it -- which
// surfaced as an unhandled rejection in whichever test file happened to be
// running at the time, not this one.
// ---------------------------------------------------------------------------
let serverCodeExecution = false;
let serverBodyLanguage = true;
/** When true, getRuntimeConfig never settles -- the page is left with
 *  whatever it chose before the server answered. */
let holdConfig = false;
vi.mock("../api/config", () => ({
  getRuntimeConfig: () =>
    holdConfig
      ? new Promise(() => {})
      : Promise.resolve({
          deployment_tier: "fast",
          providers: { llm: "gemini", stt: "groq", exec: "browser" },
          features: {
            code_execution: serverCodeExecution,
            browser_code_execution: true,
            oa_questions: true,
            websocket_streaming: true,
            body_language: serverBodyLanguage,
          },
          notices: {},
        }),
  getDefenceQuestions: () => Promise.resolve({ questions: [], used_fallback: false }),
}));

// ---------------------------------------------------------------------------
// Speech WebSocket
// ---------------------------------------------------------------------------
let wsConnected = true;
const wsStartQuestion = vi.fn();
const wsEndQuestion = vi.fn();
const wsEndSession = vi.fn();
vi.mock("../hooks/useSpeechWebSocket", () => ({
  useSpeechWebSocket: () => ({
    isConnected: wsConnected,
    sendAudioChunk: vi.fn(),
    startQuestion: wsStartQuestion,
    endQuestion: wsEndQuestion,
    endSession: wsEndSession,
  }),
}));

// ---------------------------------------------------------------------------
// Media components. jsdom has none of the APIs these need.
// ---------------------------------------------------------------------------
vi.mock("../components/AudioRecorder", () => ({
  default: ({ onStart, onStop }: { onStart?: () => void; onStop?: () => void }) => (
    <div>
      <button onClick={() => onStart?.()}>Start Answer</button>
      <button onClick={() => onStop?.()}>Stop Answer</button>
    </div>
  ),
}));
// Surfaces `enableMediaPipe`, because that prop is the whole point of the
// body-language switch: it is what decides whether MediaPipe ever looks at
// the candidate's camera. A mock that swallows props cannot see the bug.
vi.mock("../components/CameraPreview", () => ({
  default: ({ enableMediaPipe }: { enableMediaPipe?: boolean }) => (
    <div data-testid="camera" data-mediapipe={String(enableMediaPipe)} />
  ),
}));
vi.mock("../components/CodeEditor", () => ({ default: () => <div data-testid="editor" /> }));
vi.mock("../components/TestResults", () => ({ default: () => <div data-testid="test-results" /> }));
vi.mock("../components/DiagramCanvas", () => ({ default: () => <div data-testid="canvas" /> }));
vi.mock("../components/ScreenCaptureManager", () => ({ default: () => <div data-testid="screen-capture" /> }));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------
const CONFIG = {
  jobDescription: "Senior Python engineer, FastAPI, Postgres",
  interviewType: "technical",
  difficulty: "hard",
  numQuestions: 2,
};

function question(overrides: Record<string, unknown> = {}) {
  return {
    id: "q1",
    question: "Describe how you would shard a write-heavy Postgres table.",
    interview_type: "technical",
    difficulty: "hard",
    skill_tags: ["postgres"],
    evaluation_criteria: [],
    sample_answer_points: [],
    ...overrides,
  };
}

/** The question text the generator returned, once the spinner has cleared. */
const questionHeading = () => screen.findByText(/shard a write-heavy Postgres table/);

/**
 * Start an answer and wait until it has actually begun.
 *
 * `handleStartAnswer` waits 100ms after opening the question on the
 * transcriber before it arms the clock, and the real recorder keeps its Stop
 * button disabled until it is recording. A test that clicks Start and Stop
 * back to back is exercising a sequence the UI does not permit, so wait for
 * the clock -- which is what a candidate speaking into the microphone does.
 */
async function giveAnswer(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Start Answer" }));
  await screen.findByText(/Speak clearly/i); // recording is live
  await user.click(screen.getByRole("button", { name: "Stop Answer" }));
  await screen.findByText(/Answer recorded/i);
}

beforeEach(() => {
  vi.clearAllMocks();
  locationState = CONFIG;
  wsConnected = true;
  serverCodeExecution = false;
  serverBodyLanguage = true;
  holdConfig = false;
  vi.spyOn(window, "alert").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
  apiPost.mockResolvedValue({ data: { questions: [question(), question({ id: "q2" })] } });
});

describe("arriving without a configuration", () => {
  it("bounces back to the configurator instead of hanging on the spinner", async () => {
    locationState = null; // Someone opened /interview directly.
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/"));
    // The point of the guard: no model call is made for a request that
    // carries no job description.
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("treats a state object with no job description the same way", async () => {
    locationState = { interviewType: "technical", difficulty: "easy" };
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/"));
    expect(apiPost).not.toHaveBeenCalled();
  });
});

describe("generating questions", () => {
  it("asks for exactly what the configurator chose", async () => {
    render(<InterviewRoom />);
    await questionHeading();

    expect(apiPost).toHaveBeenCalledWith("/questions/generate", {
      job_description: "Senior Python engineer, FastAPI, Postgres",
      interview_type: "technical",
      difficulty: "hard",
      num_questions: 2,
    });
  });

  it("fills in defaults for a partial configuration", async () => {
    locationState = { jobDescription: "Data engineer" };
    render(<InterviewRoom />);
    await questionHeading();

    expect(apiPost).toHaveBeenCalledWith("/questions/generate", {
      job_description: "Data engineer",
      interview_type: "technical",
      difficulty: "medium",
      num_questions: 3,
    });
  });

  it("generates once even when effects are double-invoked", async () => {
    // React runs effects twice in StrictMode to surface exactly this class of
    // bug. Without the ref guard every interview costs two model calls.
    render(
      <StrictMode>
        <InterviewRoom />
      </StrictMode>,
    );
    await questionHeading();
    expect(apiPost).toHaveBeenCalledTimes(1);
  });

  it("shows the question and the position in the set", async () => {
    render(<InterviewRoom />);
    await questionHeading();
    expect(screen.getByText("Question 1 of 2")).toBeInTheDocument();
  });

  it("prices the timer from the chosen difficulty", async () => {
    const user = userEvent.setup();
    render(<InterviewRoom />);
    await questionHeading();

    // hard = 9 minutes per question. The number only becomes visible once the
    // clock is armed, which is the moment it starts to matter.
    await user.click(screen.getByRole("button", { name: "Start Answer" }));
    await waitFor(() => expect(screen.getByText("9:00")).toBeInTheDocument());
  });

  it("prices an easy interview at five minutes a question", async () => {
    const user = userEvent.setup();
    locationState = { ...CONFIG, difficulty: "easy" };
    render(<InterviewRoom />);
    await questionHeading();

    await user.click(screen.getByRole("button", { name: "Start Answer" }));
    await waitFor(() => expect(screen.getByText("5:00")).toBeInTheDocument());
  });
});

describe("when generation fails", () => {
  it("keeps the job description and explains a timeout", async () => {
    apiPost.mockRejectedValue({ code: "ECONNABORTED", message: "timeout of 60000ms exceeded" });
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    const [path, opts] = navigate.mock.calls[0];
    expect(path).toBe("/");
    // The configuration goes back untouched -- HomePage restores from it.
    expect(opts.state.restore).toEqual(CONFIG);
    expect(opts.state.error).toMatch(/took too long/i);
    expect(opts.state.error).toMatch(/kept/i);
  });

  it("names the status code when the server answered with one", async () => {
    apiPost.mockRejectedValue({ response: { status: 500 }, message: "Internal Server Error" });
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    const [, opts] = navigate.mock.calls[0];
    expect(opts.state.error).toContain("(500)");
    expect(opts.state.restore).toEqual(CONFIG);
  });

  it("says the server is busy rather than broken when it is saturated", async () => {
    // Our own concurrency gate. Reporting this as "couldn't reach the server"
    // sends the candidate to check their wifi over a problem that clears on
    // its own in seconds.
    apiPost.mockRejectedValue({
      response: {
        status: 503,
        data: { detail: "The server is busy generating for other people right now." },
      },
    });
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    const [, opts] = navigate.mock.calls[0];
    // Prefers the server's own wording, which was written for a candidate.
    expect(opts.state.error).toContain("busy generating for other people");
    expect(opts.state.error).not.toMatch(/couldn't reach/i);
    expect(opts.state.restore).toEqual(CONFIG);
  });

  it("calls a platform 502 brief rather than unreachable", async () => {
    apiPost.mockRejectedValue({ response: { status: 502 } });
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    const [, opts] = navigate.mock.calls[0];
    expect(opts.state.error).toMatch(/too busy to answer/i);
    expect(opts.state.error).toMatch(/try again/i);
  });

  it("says the server was unreachable when there was no response at all", async () => {
    apiPost.mockRejectedValue(new Error("Network Error"));
    render(<InterviewRoom />);

    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
    const [, opts] = navigate.mock.calls[0];
    expect(opts.state.error).toMatch(/couldn't reach the server/i);
    expect(opts.state.restore).toEqual(CONFIG);
  });
});

describe("the fallback-question banner", () => {
  it("warns when the backend served its canned question", async () => {
    apiPost.mockResolvedValue({ data: { questions: [question({ is_fallback: true })] } });
    render(<InterviewRoom />);
    await questionHeading();

    // Practising against a generic prompt while believing it was tailored to
    // the role is the silent failure this banner exists to prevent.
    expect(screen.getByText(/Showing a standard practice question/i)).toBeInTheDocument();
  });

  it("stays out of the way when the questions were generated properly", async () => {
    render(<InterviewRoom />);
    await questionHeading();
    expect(screen.queryByText(/Showing a standard practice question/i)).not.toBeInTheDocument();
  });
});

describe("the answer lifecycle", () => {
  it("will not start a spoken answer while the transcriber is disconnected", async () => {
    const user = userEvent.setup();
    wsConnected = false;
    render(<InterviewRoom />);
    await questionHeading();

    await user.click(screen.getByRole("button", { name: "Start Answer" }));
    // Starting the clock with no transcriber running would record silence and
    // then score the candidate on it.
    expect(wsStartQuestion).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Next Question/ })).not.toBeInTheDocument();
  });

  it("opens the question on the transcriber when it is connected", async () => {
    const user = userEvent.setup();
    render(<InterviewRoom />);
    await questionHeading();

    await user.click(screen.getByRole("button", { name: "Start Answer" }));
    await waitFor(() =>
      expect(wsStartQuestion).toHaveBeenCalledWith(
        "q1",
        "Describe how you would shard a write-heavy Postgres table.",
      ),
    );
  });

  it("offers Next only after an answer has been given", async () => {
    const user = userEvent.setup();
    render(<InterviewRoom />);
    await questionHeading();

    expect(screen.queryByRole("button", { name: /Next Question/ })).not.toBeInTheDocument();

    await giveAnswer(user);

    expect(screen.getByRole("button", { name: /Next Question/ })).toBeInTheDocument();
    expect(wsEndQuestion).toHaveBeenCalled();
  });

  it("offers Submit rather than Next on the final question", async () => {
    const user = userEvent.setup();
    apiPost.mockResolvedValue({ data: { questions: [question()] } }); // one only
    render(<InterviewRoom />);
    await questionHeading();

    await giveAnswer(user);

    expect(screen.getByRole("button", { name: /Submit Interview/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Next Question/ })).not.toBeInTheDocument();
  });

  it("advances to the second question without submitting", async () => {
    const user = userEvent.setup();
    render(<InterviewRoom />);
    await questionHeading();

    await giveAnswer(user);
    await user.click(screen.getByRole("button", { name: /Next Question/ }));

    expect(await screen.findByText("Question 2 of 2")).toBeInTheDocument();
    expect(wsEndSession).not.toHaveBeenCalled();
    // The Next button is gated again: the new question has no answer yet.
    expect(screen.queryByRole("button", { name: /Next Question/ })).not.toBeInTheDocument();
  });
});

describe("the body-language switch", () => {
  /**
   * ENABLE_BODY_LANGUAGE=false used to change nothing anywhere. /config
   * reported `body_language: true` from a literal, this page never read the
   * field, and `enableMediaPipe` was hardcoded true at both render sites, so
   * MediaPipe kept sampling the camera on a deployment that had switched the
   * analysis off. These assert the prop, not the pixels, because the prop is
   * what gates the analysis loop inside CameraPreview.
   */
  it("does not analyse the camera when the deployment has it switched off", async () => {
    serverBodyLanguage = false;
    render(<InterviewRoom />);
    await questionHeading();

    await waitFor(() =>
      expect(screen.getByTestId("camera")).toHaveAttribute("data-mediapipe", "false"),
    );
  });

  it("analyses the camera when the deployment has it switched on", async () => {
    serverBodyLanguage = true;
    render(<InterviewRoom />);
    await questionHeading();

    await waitFor(() =>
      expect(screen.getByTestId("camera")).toHaveAttribute("data-mediapipe", "true"),
    );
  });

  it("does not analyse while /config is still in flight", async () => {
    // The initial state is false on purpose. A page that starts analysing and
    // stops once the server replies has already taken the frames it was told
    // not to take, and no later correction gives them back.
    //
    // /config is held unanswered here, and the answer it would eventually give
    // is "on". So "false" below can only come from the initial state, which is
    // the whole point. An earlier version of this test let the promise resolve
    // first, and therefore passed whichever default it was given.
    holdConfig = true;
    serverBodyLanguage = true;
    render(<InterviewRoom />);

    const camera = await screen.findByTestId("camera");
    expect(camera).toHaveAttribute("data-mediapipe", "false");
  });
});
