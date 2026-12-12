/**
 * ResultsDashboard, and the defence section in particular.
 * Location: frontend/src/pages/ResultsDashboard.test.tsx
 *
 * The grounded grader produces the most useful output this product has:
 * named contradictions between what a candidate said and what their code
 * actually does -- "Says the function sorts nums first; it does not."
 *
 * Until now the person who most needed to read them never did. buildReport
 * reduces every dimension to a name and a score, so the contradictions were
 * computed on the server, returned over the wire, and discarded one
 * function before the screen. A candidate saw a low number and no reason.
 *
 * So these are mostly about the evidence surviving the trip:
 *
 *   * contradictions reach the page, verbatim;
 *   * a defence answer is told apart from an ordinary one, by the id format
 *     that carries its owning question;
 *   * an explanation that MATCHED says so, rather than showing an empty
 *     warning box -- a blank "what you got wrong" panel reads as a bug;
 *   * the section is absent entirely when nobody defended anything, rather
 *     than rendering an empty heading.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ResultsDashboard from "./ResultsDashboard";

const apiPost = vi.fn();
vi.mock("../api/client", () => ({
  api: { post: (...a: unknown[]) => apiPost(...a), get: vi.fn() },
}));

let locationState: unknown = null;
const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useNavigate: () => navigate,
    useLocation: () => ({ pathname: "/results", state: locationState, search: "", hash: "", key: "t" }),
  };
});

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ user: null, loading: false }),
}));

vi.mock("../lib/sessionHistory", () => ({
  saveSession: vi.fn(),
}));

vi.mock("../theme/ThemeToggle", () => ({ default: () => null }));

/** An engine payload shaped like the real evaluator's. */
function technicalEngine({
  score = 70,
  grounding = null as number | null,
  contradictions = [] as string[],
  feedback = "Explains the lookup correctly.",
} = {}) {
  const dimensions: any[] = [
    { dimension: "relevance", dimension_name: "Relevance to the Question", score: 90, evidence: [] },
    { dimension: "technical_correctness", dimension_name: "Technical Accuracy", score, evidence: [] },
  ];
  if (grounding !== null) {
    dimensions.splice(1, 0, {
      dimension: "grounding",
      dimension_name: "Grounded in the Submitted Code",
      score: grounding,
      feedback,
      evidence: contradictions,
    });
  }
  return {
    engine: "technical",
    engine_name: "Technical Correctness",
    score,
    assessed: true,
    critical: true,
    description: "Is the answer right?",
    feedback,
    dimensions,
    evidence: [],
  };
}

function evaluation(over: Record<string, unknown> = {}) {
  return {
    engines: [technicalEngine()],
    strengths: [],
    weaknesses: [],
    improvement_suggestions: [],
    notes: [],
    evaluation_available: true,
    ...over,
  };
}

/** sessionData with one ordinary answer and optionally a defence answer. */
function sessionData(defence?: { question_id: string; question_text: string }) {
  const qs: any[] = [
    {
      question_id: "q1",
      question_text: "How would you shard a write-heavy table?",
      transcript: "Partition by tenant.",
      code_submissions: [{ code: "def f():\n    return 1", language: "python" }],
    },
  ];
  if (defence) qs.push({ ...defence, transcript: "It sorts the array first." });
  return { questions: qs };
}

function renderPage() {
  return render(<ResultsDashboard />);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "error").mockImplementation(() => {});
  locationState = {
    sessionId: "s1",
    sessionData: sessionData(),
    questions: [{ id: "q1", question: "How would you shard?", interview_type: "technical" }],
  };
  apiPost.mockResolvedValue({ data: evaluation() });
});

describe("when nothing was defended", () => {
  it("shows no defence section at all", async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/Ratings by area/i)).toBeInTheDocument());
    // An empty heading is worse than no heading.
    expect(screen.queryByText(/Explaining your code/i)).not.toBeInTheDocument();
  });
});

describe("when the explanation did not match the code", () => {
  beforeEach(() => {
    locationState = {
      sessionId: "s1",
      sessionData: sessionData({
        question_id: "defence::q1::0",
        question_text: "You used a dict for seen. What breaks if it becomes a list?",
      }),
      questions: [{ id: "q1", question: "How would you shard?", interview_type: "technical" }],
    };
    apiPost.mockImplementation((_url: string, body: any) => {
      if (String(body?.question_id).startsWith("defence::")) {
        return Promise.resolve({
          data: evaluation({
            engines: [
              technicalEngine({
                score: 0,
                grounding: 0,
                contradictions: [
                  "Says the function sorts nums first; it does not.",
                  "Says it returns the values; it returns indices.",
                ],
                feedback: "This explanation does not match the code that was submitted.",
              }),
            ],
          }),
        });
      }
      return Promise.resolve({ data: evaluation() });
    });
  });

  it("shows the question that was asked", async () => {
    renderPage();
    expect(
      await screen.findByText(/You used a dict for seen\. What breaks if it becomes a list\?/),
    ).toBeInTheDocument();
  });

  it("shows every contradiction, verbatim", async () => {
    renderPage();
    // The whole point. A score says they did badly; these say what they
    // believed that was not true of their own code.
    expect(
      await screen.findByText("Says the function sorts nums first; it does not."),
    ).toBeInTheDocument();
    expect(screen.getByText("Says it returns the values; it returns indices.")).toBeInTheDocument();
  });

  it("labels them as things the code does not do", async () => {
    renderPage();
    expect(
      await screen.findByText(/What you said that the code does not do/i),
    ).toBeInTheDocument();
  });

  it("says what to do about it", async () => {
    renderPage();
    expect(await screen.findByText(/re-reading your solution against each of these/i))
      .toBeInTheDocument();
  });

  it("reports both the answer score and the match score", async () => {
    renderPage();
    await screen.findByText(/Explaining your code/i);
    expect(screen.getByText(/Matches your code/i)).toBeInTheDocument();
  });

  it("explains that the grading is against their code, not a model answer", async () => {
    renderPage();
    expect(
      await screen.findByText(/graded against the code you actually submitted/i),
    ).toBeInTheDocument();
  });

  it("does not claim the explanation matched", async () => {
    renderPage();
    await screen.findByText(/Explaining your code/i);
    expect(screen.queryByText(/Your explanation matched the code/i)).not.toBeInTheDocument();
  });
});

describe("when the explanation matched", () => {
  beforeEach(() => {
    locationState = {
      sessionId: "s1",
      sessionData: sessionData({
        question_id: "defence::q1::0",
        question_text: "Walk me through the cost of this.",
      }),
      questions: [{ id: "q1", question: "How would you shard?", interview_type: "technical" }],
    };
    apiPost.mockImplementation((_url: string, body: any) =>
      Promise.resolve({
        data: String(body?.question_id).startsWith("defence::")
          ? evaluation({
              engines: [technicalEngine({ score: 85, grounding: 95, contradictions: [] })],
            })
          : evaluation(),
      }),
    );
  });

  it("says so, rather than showing an empty warning box", async () => {
    renderPage();
    // A blank "what you got wrong" panel reads as a bug, not as praise.
    expect(await screen.findByText(/Your explanation matched the code/i)).toBeInTheDocument();
    expect(screen.queryByText(/What you said that the code does not do/i)).not.toBeInTheDocument();
  });

  it("still shows the scores", async () => {
    renderPage();
    await screen.findByText(/Explaining your code/i);
    expect(screen.getByText(/Matches your code/i)).toBeInTheDocument();
  });
});

describe("when grounding is low but nothing specific was named", () => {
  // The grader can score an explanation low without listing contradictions.
  // With no evidence to show AND no match to claim, the honest output is
  // the scores and the feedback, and silence on both counts.
  //
  // Mutation testing found this: forcing `grounded` to true failed nothing,
  // because every other test has contradictions and never reaches it.
  beforeEach(() => {
    locationState = {
      sessionId: "s1",
      sessionData: sessionData({
        question_id: "defence::q1::0",
        question_text: "What is the cost of this on ten million items?",
      }),
      questions: [{ id: "q1", question: "How would you shard?", interview_type: "technical" }],
    };
    apiPost.mockImplementation((_url: string, body: any) =>
      Promise.resolve({
        data: String(body?.question_id).startsWith("defence::")
          ? evaluation({
              engines: [
                technicalEngine({
                  score: 20,
                  grounding: 25,
                  contradictions: [],
                  feedback: "Vague about what the code actually does.",
                }),
              ],
            })
          : evaluation(),
      }),
    );
  });

  it("does not claim the explanation matched", async () => {
    renderPage();
    await screen.findByText(/Explaining your code/i);
    expect(screen.queryByText(/Your explanation matched the code/i)).not.toBeInTheDocument();
  });

  it("shows no empty contradiction box either", async () => {
    renderPage();
    await screen.findByText(/Explaining your code/i);
    expect(screen.queryByText(/What you said that the code does not do/i)).not.toBeInTheDocument();
  });

  it("still gives them the feedback and the scores", async () => {
    renderPage();
    expect(await screen.findByText(/Vague about what the code actually does/i)).toBeInTheDocument();
    expect(screen.getByText(/Matches your code/i)).toBeInTheDocument();
  });
});

describe("telling a defence answer from an ordinary one", () => {
  it("only the defence answer gets a card", async () => {
    locationState = {
      sessionId: "s1",
      sessionData: sessionData({
        question_id: "defence::q1::0",
        question_text: "Why a dict?",
      }),
      questions: [{ id: "q1", question: "How would you shard?", interview_type: "technical" }],
    };
    apiPost.mockImplementation((_url: string, body: any) =>
      Promise.resolve({
        data: String(body?.question_id).startsWith("defence::")
          ? evaluation({ engines: [technicalEngine({ grounding: 40, contradictions: ["x"] })] })
          : evaluation(),
      }),
    );
    renderPage();

    const heading = await screen.findByText(/Explaining your code/i);
    const section = heading.closest("div")?.parentElement as HTMLElement;
    // The ordinary question must not appear here; it has no code to be
    // grounded in and no contradictions to show.
    expect(within(section).queryByText(/shard a write-heavy table/i)).not.toBeInTheDocument();
    expect(within(section).getByText("Why a dict?")).toBeInTheDocument();
  });
});
