/**
 * HomePage behaviour tests.
 * Location: frontend/src/pages/HomePage.test.tsx
 *
 * The landing page is the only route every visitor reaches, and it carries
 * four pieces of logic that break silently:
 *
 *   * the **capability gate** that hides Coding (OA) when the backend reports
 *     `oa_questions: false`. Break it and a candidate picks an interview type
 *     this deployment cannot run; the failure surfaces several screens later;
 *   * the **duration estimate**, the only number shown before someone commits
 *     their time;
 *   * **history scoping** -- an anonymous visitor must see nothing, not the
 *     count belonging to whoever last used the browser;
 *   * **form restore** after a failed start, so a long job description is not
 *     retyped because a model provider was briefly slow.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import HomePage from "./HomePage";
import { ThemeProvider } from "../theme/ThemeProvider";
import type { RuntimeConfig } from "../api/config";

// ---------------------------------------------------------------------------
// Mocks. Each stands in for something needing a server or a real router.
// ---------------------------------------------------------------------------
const navigate = vi.fn();
let locationState: unknown = null;

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useNavigate: () => navigate,
    useLocation: () => ({ pathname: "/", state: locationState, search: "", hash: "", key: "t" }),
  };
});

let runtimeConfig: RuntimeConfig;
vi.mock("../api/config", () => ({
  getRuntimeConfig: () => Promise.resolve(runtimeConfig),
}));

let currentUser: { id: string; username: string } | null = null;
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ user: currentUser, loading: false }),
}));

let sessionCountValue = 0;
// The page reads its count through practiceHistory now, which asks the server
// for a signed-in user and falls back to the browser store. Mocked async,
// because that is what the page awaits -- a mock that resolved synchronously
// would hide a missing await.
vi.mock("../lib/practiceHistory", () => ({
  countSessions: (userId?: string | null) =>
    Promise.resolve(userId ? sessionCountValue : 0),
}));

function config(features: Partial<RuntimeConfig["features"]> = {}): RuntimeConfig {
  return {
    deployment_tier: "fast",
    providers: { llm: "groq", stt: "deepgram", exec: "none" },
    features: {
      code_execution: false,
      oa_questions: false,
      websocket_streaming: true,
      body_language: true,
      ...features,
    },
    notices: {},
  };
}

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

const TYPE_LABELS = /^(Technical|System Design|Behavioral|Coding \(OA\))$/;

/** The interview-type buttons currently on the page, by visible label. */
function typeButtons(): string[] {
  return screen
    .getAllByRole("button")
    .map((b) => b.textContent?.trim() ?? "")
    .filter((t) => TYPE_LABELS.test(t));
}

const startButton = () => screen.getByRole("button", { name: /start practice interview/i });
const jdField = () => screen.getByRole("textbox");

beforeEach(() => {
  navigate.mockReset();
  locationState = null;
  currentUser = null;
  sessionCountValue = 0;
  runtimeConfig = config();
});

describe("the Coding (OA) capability gate", () => {
  it("withdraws Coding once the backend reports oa_questions: false", async () => {
    renderPage();
    // Before /config answers, runtime is null and every type is offered --
    // hiding a type and then showing it would be the worse flicker.
    expect(typeButtons()).toContain("Coding (OA)");
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    expect(typeButtons()).toEqual(["Technical", "System Design", "Behavioral"]);
  });

  it("keeps Coding when the backend reports it available", async () => {
    runtimeConfig = config({ oa_questions: true, code_execution: true });
    renderPage();
    await waitFor(() => expect(screen.getByText(/Evaluation engines/i)).toBeInTheDocument());
    expect(typeButtons()).toContain("Coding (OA)");
  });

  it("says why Coding is missing instead of silently dropping it", async () => {
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(/code-execution backend/i)).toBeInTheDocument(),
    );
  });

  it("says where the code runs when there is no server sandbox", async () => {
    // The hosted tier offers coding questions by running Python in the
    // browser. The old copy apologised for a feature that now works; the new
    // line sets the expectation that this is practice feedback.
    runtimeConfig = config({ oa_questions: true, code_execution: false });
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(/run Python in your browser/i)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/doesn't have/i)).not.toBeInTheDocument();
    expect(typeButtons()).toContain("Coding (OA)");
  });

  it("says nothing about the browser when the server can run code", async () => {
    runtimeConfig = config({ oa_questions: true, code_execution: true });
    renderPage();
    await waitFor(() => expect(typeButtons()).toContain("Coding (OA)"));
    expect(screen.queryByText(/run Python in your browser/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/code-execution backend/i)).not.toBeInTheDocument();
  });

  it("does not restart an OA interview that was restored from a failed attempt", async () => {
    // Someone whose OA start failed is sent back with interviewType: "oa".
    // The gate has to override the restore, or the same start fails again.
    locationState = { restore: { jobDescription: "Backend engineer", interviewType: "oa" } };
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));

    await userEvent.click(startButton());
    expect(navigate).toHaveBeenCalledWith(
      "/interview",
      expect.objectContaining({ state: expect.objectContaining({ interviewType: "technical" }) }),
    );
  });
});

describe("starting an interview", () => {
  it("refuses to start without a job description", async () => {
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    // Questions grounded in an empty job description are generic ones.
    expect(startButton()).toBeDisabled();
  });

  it("still refuses when the description is only whitespace", async () => {
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));

    await user.type(jdField(), "    ");
    expect(startButton()).toBeDisabled();
  });

  it("carries the chosen settings into the interview route", async () => {
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));

    await user.type(jdField(), "Senior Python engineer, FastAPI, Postgres");
    await user.click(screen.getByRole("button", { name: "System Design" }));
    await user.click(screen.getByRole("radio", { name: "hard" }));
    await user.click(startButton());

    expect(navigate).toHaveBeenCalledWith("/interview", {
      state: {
        jobDescription: "Senior Python engineer, FastAPI, Postgres",
        interviewType: "system_design",
        difficulty: "hard",
        numQuestions: 3,
      },
    });
  });
});

describe("the duration estimate", () => {
  // The only number shown before someone commits their time: 5/7/9 minutes
  // per question by difficulty, times the question count.
  it("tracks the question count", async () => {
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    expect(screen.getByText(/21 min . 3 questions . 7 min each/)).toBeInTheDocument();

    // A range input responds to neither typing nor arrow keys under jsdom.
    fireEvent.change(screen.getByLabelText(/^Questions$/i), { target: { value: "5" } });
    expect(screen.getByText(/35 min . 5 questions . 7 min each/)).toBeInTheDocument();
  });

  it("says which difficulty is chosen, not just which looks chosen", async () => {
    // These were three bare buttons with the selection carried entirely by
    // a background colour, so a screen reader announced "easy, medium,
    // hard" and no way to tell them apart.
    const user = userEvent.setup();
    renderPage();

    const group = screen.getByRole("radiogroup", { name: /Difficulty/i });
    expect(within(group).getByRole("radio", { name: "medium" })).toBeChecked();

    await user.click(within(group).getByRole("radio", { name: "hard" }));

    expect(within(group).getByRole("radio", { name: "hard" })).toBeChecked();
    expect(within(group).getByRole("radio", { name: "medium" })).not.toBeChecked();
  });

  it("tracks the difficulty", async () => {
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));

    await user.click(screen.getByRole("radio", { name: "easy" }));
    expect(screen.getByText(/15 min . 3 questions . 5 min each/)).toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: "hard" }));
    expect(screen.getByText(/27 min . 3 questions . 9 min each/)).toBeInTheDocument();
  });
});

describe("practice history", () => {
  it("shows an anonymous visitor nothing, even with sessions in this browser", async () => {
    sessionCountValue = 7; // Left behind by whoever used this browser last.
    currentUser = null;
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));

    expect(screen.queryByText(/welcome back/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/practice session/i)).not.toBeInTheDocument();
  });

  it("shows a signed-in user their own count", async () => {
    sessionCountValue = 7;
    currentUser = { id: "u1", username: "mandar" };
    renderPage();
    expect(await screen.findByText("Welcome back, mandar")).toBeInTheDocument();
    expect(screen.getByText(/You've completed 7 practice sessions/)).toBeInTheDocument();
  });

  it("keeps the count singular at one session", async () => {
    sessionCountValue = 1;
    currentUser = { id: "u1", username: "mandar" };
    renderPage();
    expect(await screen.findByText(/You've completed 1 practice session$/)).toBeInTheDocument();
  });

  it("stays hidden for a signed-in user with no history", async () => {
    sessionCountValue = 0;
    currentUser = { id: "u1", username: "mandar" };
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    expect(screen.queryByText(/welcome back/i)).not.toBeInTheDocument();
  });
});

describe("recovering from a failed start", () => {
  it("restores the form and says what went wrong", async () => {
    locationState = {
      error: "Question generation timed out.",
      restore: {
        jobDescription: "Staff engineer, distributed systems",
        interviewType: "system_design",
        difficulty: "hard",
        numQuestions: 4,
      },
    };
    renderPage();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't start that interview");
    expect(alert).toHaveTextContent("Question generation timed out.");

    expect(jdField()).toHaveValue("Staff engineer, distributed systems");
    expect(screen.getByLabelText(/^Questions$/i)).toHaveValue("4");
    expect(screen.getByText(/36 min . 4 questions . 9 min each/)).toBeInTheDocument();
  });

  it("clears the history entry so a refresh does not resurrect the banner", async () => {
    locationState = { error: "Provider unavailable." };
    renderPage();
    await screen.findByRole("alert");
    expect(navigate).toHaveBeenCalledWith(".", { replace: true, state: null });
  });

  it("shows no banner on a clean visit", async () => {
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the legal links", () => {
  // A product that records camera and microphone has to reach these from the
  // page every visitor lands on.
  it("point at the privacy notice and the terms", async () => {
    renderPage();
    await waitFor(() => expect(typeButtons()).not.toContain("Coding (OA)"));
    expect(screen.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(screen.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
  });
});
