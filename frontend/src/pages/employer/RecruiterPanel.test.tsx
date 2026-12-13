/**
 * RecruiterPanel behaviour tests.
 * Location: frontend/src/pages/employer/RecruiterPanel.test.tsx
 *
 * Every button in the decision drawer has a consequence outside this app:
 * Advance and Reject send the candidate an email, Schedule must not. The page
 * promises exactly that in its own footnote, and the flag that controls it is
 * a positional boolean computed inline (`verdict !== "schedule_live"`) — the
 * kind of argument that is silently wrong after a refactor and only noticed
 * when a candidate receives a rejection they should not have.
 *
 * The integrity column is the other thing worth holding: it sums counts
 * across flag types, and reading "Clean" on a candidate who tab-switched
 * eleven times is a decision made on false information.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import RecruiterPanel from "./RecruiterPanel";
import { ThemeProvider } from "../../theme/ThemeProvider";

const listAssessments = vi.fn();
const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const candidates = vi.fn();
const candidateDetail = vi.fn();
const decision = vi.fn();
const review = vi.fn();
vi.mock("../../api/platform", () => ({
  recruiterApi: {
    candidates: (...a: unknown[]) => candidates(...a),
    candidateDetail: (...a: unknown[]) => candidateDetail(...a),
    decision: (...a: unknown[]) => decision(...a),
    review: (...a: unknown[]) => review(...a),
  },
  assessmentApi: {
    list: (...a: unknown[]) => listAssessments(...a),
  },
}));

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "e1", username: "recruiter", role: "employer_admin" }, logout: vi.fn() }),
}));

function integrity(overrides: Record<string, unknown> = {}) {
  return {
    assessed: true,
    score: 0,
    level: "none",
    flagged: false,
    contributions: [],
    not_monitored: [],
    ...overrides,
  };
}

function row(overrides: Record<string, unknown> = {}) {
  return {
    attempt_id: "at1",
    candidate_username: "dana",
    overall_score: 72,
    proctoring_summary: {},
    integrity: integrity(),
    verdict: "pending_review",
    ...overrides,
  };
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    attempt: {
      id: "at1",
      candidate_username: "dana",
      overall_score: 72,
      scoring: { per_question: [{ type: "mcq", scoring_mode: "auto", score: 8, max_score: 10 }] },
    },
    assessment_title: "SDE Intern",
    events: [],
    ...overrides,
  };
}

/**
 * The cell under a named column header.
 *
 * Indexing cells by position broke the moment a column was added, which is
 * a failure of the test rather than of the panel. Resolving through the
 * header keeps it honest about what it is actually asserting.
 */
function cellUnder(header: string) {
  const headers = screen.getAllByRole("columnheader").map((h) => h.textContent?.trim());
  const index = headers.indexOf(header);
  if (index < 0) throw new Error(`No "${header}" column. Headers: ${headers.join(", ")}`);
  return screen.getAllByRole("cell")[index];
}

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <RecruiterPanel />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

/**
 * Open the decision drawer for the first candidate and return its action row.
 *
 * Scoped deliberately, twice over. "Schedule" is also an employer nav item,
 * rendered twice by AppShell (desktop and mobile), so an unscoped query
 * could pass by clicking navigation. And the scorecard above the bar now has
 * its own Advance / Schedule / Reject, which is a different act on a
 * different row -- resolving through the bar's own testid keeps the two
 * apart rather than letting a test file a review and call it a decision.
 */
async function openDrawer(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Review" }));
  return within(await screen.findByTestId("decision-actions"));
}

beforeEach(() => {
  vi.clearAllMocks();
  // Two assessments by default, so the panel does not auto-scope to one
  // and the tests that are not about the filter see every row.
  listAssessments.mockResolvedValue([
    { id: "as1", title: "SDE Intern" },
    { id: "as2", title: "Backend Screen" },
  ]);
  candidates.mockResolvedValue([row()]);
  candidateDetail.mockResolvedValue(detail());
  decision.mockResolvedValue({ status: "ok" });
  review.mockResolvedValue({ status: "ok" });
});

describe("the candidate table", () => {
  it("explains the empty panel rather than showing a bare table", async () => {
    candidates.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();
  });

  it("marks a watched candidate with no signals as clean", async () => {
    renderPage();
    expect(await screen.findByText("Clean")).toBeInTheDocument();
  });

  it("shows the level, not a count of events", async () => {
    // The column used to print the sum of every proctoring event, which made
    // a blocked copy worth as much as a second face on camera.
    candidates.mockResolvedValue([
      row({
        proctoring_summary: { tab_switch: 3, face_lost: 2, paste_blocked: 1 },
        integrity: integrity({ score: 41.2, level: "medium", flagged: true }),
      }),
    ]);
    renderPage();
    expect(await screen.findByText("Medium")).toBeInTheDocument();
    expect(screen.queryByText("6 flags")).not.toBeInTheDocument();
    expect(screen.queryByText("Clean")).not.toBeInTheDocument();
  });

  it("will not call an unmonitored attempt clean", async () => {
    // The most misleading thing this cell could say. No camera, no mic, no
    // fullscreen means no evidence -- which is not the same as good evidence.
    candidates.mockResolvedValue([
      row({ integrity: integrity({ assessed: false, not_monitored: ["require_camera"] }) }),
    ]);
    renderPage();
    expect(await screen.findByText("Not monitored")).toBeInTheDocument();
    expect(screen.queryByText("Clean")).not.toBeInTheDocument();
  });

  it("shows a high level distinctly from a medium one", async () => {
    candidates.mockResolvedValue([
      row({ integrity: integrity({ score: 71, level: "high", flagged: true }) }),
    ]);
    renderPage();
    expect(await screen.findByText("High")).toBeInTheDocument();
  });

  it("falls back to raw counts for attempts recorded before the weighted read", async () => {
    candidates.mockResolvedValue([
      row({ integrity: undefined, proctoring_summary: { tab_switch: 3, face_lost: 2 } }),
    ]);
    renderPage();
    // Deliberately "events", not "flags": these were never weighted, so
    // presenting them as a judgement would be inventing one.
    expect(await screen.findByText("5 events")).toBeInTheDocument();
  });

  it("survives a row whose proctoring summary is missing entirely", async () => {
    candidates.mockResolvedValue([row({ proctoring_summary: undefined })]);
    renderPage();
    expect(await screen.findByText("Clean")).toBeInTheDocument();
  });

  it("shows the candidate and their score", async () => {
    renderPage();
    await screen.findAllByRole("cell");
    expect(cellUnder("Candidate")).toHaveTextContent("dana");
    expect(cellUnder("Score")).toHaveTextContent("72/100");
  });
});

describe("the decision drawer", () => {
  it("opens on the candidate that was chosen", async () => {
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(candidateDetail).toHaveBeenCalledWith("at1");
    expect(screen.getByTestId("drawer-assessment")).toHaveTextContent("SDE Intern");
    expect(screen.getByText("8/10")).toBeInTheDocument();
  });

  it("shows what produced the integrity level, not just the level", async () => {
    // A level on its own reads as a verdict. The contributions are what make
    // it a prompt for review.
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        integrity: {
          assessed: true,
          score: 45,
          level: "medium",
          flagged: true,
          contributions: [
            {
              type: "multi_face_detected",
              count: 1,
              points: 35,
              description: "Another face was visible",
              caveat: "A reflection, a poster or someone walking past can trigger this.",
            },
            {
              type: "tab_switch",
              count: 8,
              points: 10,
              description: "The window lost focus 8 times",
              caveat: "The noisiest signal here: OS dialogs and notifications both fire it.",
            },
          ],
          not_monitored: [],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByText("Another face was visible")).toBeInTheDocument();
    expect(screen.getByText("The window lost focus 8 times")).toBeInTheDocument();
    // Every contribution carries its innocent explanation. A reviewer who
    // only ever sees the damning reading starts treating flags as findings.
    expect(screen.getByText(/reflection, a poster/i)).toBeInTheDocument();
    expect(screen.getByText(/noisiest signal/i)).toBeInTheDocument();
    expect(screen.getByText(/reason to look, not a finding/i)).toBeInTheDocument();
  });

  it("says plainly when nothing was being watched", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        integrity: {
          assessed: false,
          score: 0,
          level: "none",
          flagged: false,
          contributions: [],
          not_monitored: ["require_camera", "require_mic"],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByText(/no proctoring enabled/i)).toBeInTheDocument();
    expect(screen.getByText(/not the same as a clean result/i)).toBeInTheDocument();
  });

  it("names the signals the score could not cover", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        integrity: {
          assessed: true,
          score: 10,
          level: "low",
          flagged: false,
          contributions: [
            { type: "tab_switch", count: 8, points: 10, description: "The window lost focus 8 times", caveat: "Noisy." },
          ],
          not_monitored: ["require_camera"],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    // Partial coverage has to be visible, or absence of camera signals reads
    // as evidence that nothing happened on camera.
    expect(screen.getByText(/not covered: camera/i)).toBeInTheDocument();
  });

  it("states plainly when no violations were recorded", async () => {
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);
    expect(screen.getByText("No violations recorded")).toBeInTheDocument();
  });

  it("names each violation and when it happened", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ events: [{ id: "e1", type: "multi_face_detected", at: "2026-01-02T10:04:00Z" }] }),
    );
    renderPage();
    await openDrawer(user);

    // The raw enum name is not something a recruiter should have to decode.
    expect(screen.getByText("Multiple faces")).toBeInTheDocument();
    expect(screen.queryByText("multi_face_detected")).not.toBeInTheDocument();
  });

  it("falls back to the raw type for a flag it has no label for", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ events: [{ id: "e1", type: "some_new_signal", at: "2026-01-02T10:04:00Z" }] }),
    );
    renderPage();
    await openDrawer(user);
    // Better an unfamiliar word than a blank row that hides a violation.
    expect(screen.getByText("some_new_signal")).toBeInTheDocument();
  });
});

describe("recording a verdict", () => {
  it("emails the candidate when advancing them", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);

    await user.click(actions.getByRole("button", { name: "Advance" }));
    await waitFor(() => expect(decision).toHaveBeenCalledWith("at1", "advance", undefined, true));
  });

  it("emails the candidate when rejecting them", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);

    await user.click(actions.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(decision).toHaveBeenCalledWith("at1", "reject", undefined, true));
  });

  it("sends no email when scheduling a live round", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);

    await user.click(actions.getByRole("button", { name: "Schedule" }));
    // The invitation goes out from the scheduler once a slot exists. Mailing
    // the candidate here would promise a time nobody has picked.
    await waitFor(() =>
      expect(decision).toHaveBeenCalledWith("at1", "schedule_live", undefined, false),
    );
  });

  it("carries the attempt into the scheduler", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);

    await user.click(actions.getByRole("button", { name: "Schedule" }));
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith("/employer/scheduler", { state: { attemptId: "at1" } }),
    );
  });

  it("closes the drawer and refreshes the table after a final verdict", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);
    expect(candidates).toHaveBeenCalledTimes(1);

    await user.click(actions.getByRole("button", { name: "Advance" }));

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Advance" })).not.toBeInTheDocument(),
    );
    // The row's verdict has changed, so the stale table has to go.
    expect(candidates).toHaveBeenCalledTimes(2);
  });

  it("leaves the panel alone when scheduling, because the page is changing", async () => {
    const user = userEvent.setup();
    renderPage();
    const actions = await openDrawer(user);

    await user.click(actions.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(navigate).toHaveBeenCalled());
    expect(candidates).toHaveBeenCalledTimes(1);
  });
});

describe("the AI-use column", () => {
  // A different question from integrity. Not "was anything suspicious" --
  // using an assistant is permitted where the assessment allows it -- but
  // "how much of this did they write".
  it("shows a dash when no assistant was offered", async () => {
    candidates.mockResolvedValue([
      row({ ai_usage: { available: false, used: false, total_turns: 0, overall_agent_share: null, notable: false } }),
    ]);
    renderPage();
    await screen.findAllByRole("cell");
    // Rendering 0% here would claim the candidate wrote everything unaided
    // on evidence nobody collected -- the mistake the integrity column used
    // to make with "Clean".
    expect(cellUnder("AI use")).toHaveTextContent("—");
    expect(cellUnder("AI use")).not.toHaveTextContent("0%");
  });

  it("distinguishes offered-and-declined from never-offered", async () => {
    candidates.mockResolvedValue([
      row({ ai_usage: { available: true, used: false, total_turns: 0, overall_agent_share: null, notable: false } }),
    ]);
    renderPage();
    await screen.findAllByRole("cell");
    // Declining help that was there is a finding; it is not the same as
    // nobody looking.
    expect(cellUnder("AI use")).toHaveTextContent("Not used");
  });

  it("reports the share when an agent wrote some of it", async () => {
    candidates.mockResolvedValue([
      row({ ai_usage: { available: true, used: true, total_turns: 6, overall_agent_share: 0.82, notable: true } }),
    ]);
    renderPage();
    await screen.findAllByRole("cell");
    expect(cellUnder("AI use")).toHaveTextContent("82% agent");
  });

  it("falls back to a turn count when nothing with code was submitted", async () => {
    candidates.mockResolvedValue([
      row({ ai_usage: { available: true, used: true, total_turns: 3, overall_agent_share: null, notable: false } }),
    ]);
    renderPage();
    await screen.findAllByRole("cell");
    expect(cellUnder("AI use")).toHaveTextContent("3 turns");
  });

  it("falls back to a dash on an older response with no usage field", async () => {
    candidates.mockResolvedValue([row({ ai_usage: undefined })]);
    renderPage();
    await screen.findAllByRole("cell");
    expect(cellUnder("AI use")).toHaveTextContent("—");
  });
});

describe("the assistant panel in the drawer", () => {
  it("shows the lines the share was built from", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        ai_usage: {
          available: true,
          used: true,
          total_turns: 4,
          by_mode: { ask: 2, agent: 2 },
          redactions: 1,
          overall_agent_share: 0.75,
          notable: true,
          per_question: [
            {
              question_id: "q1",
              agent_share: 0.75,
              submitted_lines: 8,
              matched_lines: 6,
              agent_turns: 2,
              examples: ["seen[n] = i", "return [seen[target - n], i]"],
            },
          ],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByText(/75% of the submitted code matched/i)).toBeInTheDocument();
    // A share is an assertion; the lines are what a reviewer can check.
    expect(screen.getByText("seen[n] = i")).toBeInTheDocument();
    expect(screen.getByText(/renaming variables lowers it/i)).toBeInTheDocument();
    expect(screen.getByText(/the defence score is what answers that/i)).toBeInTheDocument();
  });

  it("reports refused requests without treating them as findings", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        ai_usage: {
          available: true, used: true, total_turns: 3, by_mode: { ask: 3 },
          redactions: 2, overall_agent_share: 0, notable: false, per_question: [],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByText(/2 requests for code in a mode that does not write it/i))
      .toBeInTheDocument();
    expect(screen.getByText(/those were refused/i)).toBeInTheDocument();
  });

  it("says plainly when an available assistant went unused", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        ai_usage: {
          available: true, used: false, total_turns: 0,
          overall_agent_share: null, notable: false, per_question: [],
        },
      }),
    );
    renderPage();
    await openDrawer(user);
    expect(screen.getByText(/was available on this assessment and was not used/i))
      .toBeInTheDocument();
  });

  it("shows nothing at all when no assistant was offered", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(detail({ ai_usage: { available: false, used: false, total_turns: 0, overall_agent_share: null, notable: false } }));
    renderPage();
    await openDrawer(user);
    expect(screen.queryByText(/assistant use/i)).not.toBeInTheDocument();
  });
});

describe("the verdict column", () => {
  it("reads as words, not as an enum", async () => {
    candidates.mockResolvedValue([row({ verdict: "pending_review" })]);
    renderPage();
    await screen.findAllByRole("cell");
    expect(cellUnder("Verdict")).toHaveTextContent("pending review");
  });
});

describe("the matches column", () => {
  function match(over: Record<string, unknown> = {}) {
    return {
      attempt_id: "at1",
      other_attempt_id: "at9",
      question_id: "q1",
      similarity: 0.94,
      shared_hashes: 20,
      assistant_explains: false,
      structural: true,
      notable: true,
      ...over,
    };
  }

  it("shows the share when a submission matches another", async () => {
    candidates.mockResolvedValue([row({ compared: true, similarity: match() })]);
    renderPage();
    await screen.findByText("dana");

    expect(within(cellUnder("Matches")).getByText(/94%/)).toBeInTheDocument();
  });

  it("distinguishes 'nothing matched' from 'nobody was compared'", async () => {
    // The whole point of the column. A dash where a comparison never ran
    // reads as a clean result, and nobody earned it.
    candidates.mockResolvedValue([row({ compared: true, similarity: null })]);
    const { unmount } = renderPage();
    await screen.findByText("dana");
    expect(within(cellUnder("Matches")).getByText("No match")).toBeInTheDocument();
    unmount();

    candidates.mockResolvedValue([row({ compared: false, similarity: null })]);
    renderPage();
    await screen.findByText("dana");
    expect(within(cellUnder("Matches")).queryByText("No match")).not.toBeInTheDocument();
    expect(within(cellUnder("Matches")).getByText("—")).toBeInTheDocument();
  });

  it("marks a match the assistant explains", async () => {
    // Two candidates who both asked an agent get the same code back
    // without having met. Rendering that the same as collusion would
    // punish them for using a tool the assessment permitted.
    candidates.mockResolvedValue([
      row({
        compared: true,
        similarity: match({ assistant_explains: true, notable: false, similarity: 1 }),
      }),
    ]);
    renderPage();
    await screen.findByText("dana");

    expect(within(cellUnder("Matches")).getByText(/\(assistant\)/)).toBeInTheDocument();
  });
});

describe("the matches section of the drawer", () => {
  function similarity(over: Record<string, unknown> = {}) {
    return {
      compared: true,
      cohort_size: 12,
      truncated: false,
      baseline_applied: true,
      matches: [
        {
          attempt_id: "at1",
          other_attempt_id: "at9",
          question_id: "q1",
          similarity: 0.94,
          shared_hashes: 20,
          assistant_explains: false,
          structural: true,
          notable: true,
        },
      ],
      ...over,
    };
  }

  it("names the other attempt, because a share with nobody named cannot be checked", async () => {
    candidateDetail.mockResolvedValue(detail({ similarity: similarity() }));
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(await screen.findByText("at9")).toBeInTheDocument();
    expect(screen.getByText(/94%/)).toBeInTheDocument();
  });

  it("says when it compared and found nothing", async () => {
    candidateDetail.mockResolvedValue(detail({ similarity: similarity({ matches: [] }) }));
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(
      await screen.findByText(/Compared against the rest of this assessment/),
    ).toBeInTheDocument();
  });

  it("renders nothing when no comparison ran", async () => {
    candidateDetail.mockResolvedValue(
      detail({ similarity: { compared: false, matches: [], cohort_size: 0 } }),
    );
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);
    await screen.findByTestId("drawer-assessment");

    expect(screen.queryByText(/Matches other submissions/)).not.toBeInTheDocument();
  });

  it("explains an assistant-driven match instead of implying collusion", async () => {
    candidateDetail.mockResolvedValue(
      detail({
        similarity: similarity({
          matches: [
            {
              attempt_id: "at1",
              other_attempt_id: "at9",
              question_id: "q1",
              similarity: 1,
              shared_hashes: 30,
              assistant_explains: true,
              structural: true,
              notable: false,
            },
          ],
        }),
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(
      await screen.findByText(/An agent gives the same answer to the same question/),
    ).toBeInTheDocument();
    expect(screen.getByText(/not counted towards integrity/)).toBeInTheDocument();
  });

  it("warns that a small cohort could not have found a partial copy", async () => {
    // Without this, "nothing matched" on a three-person assessment reads
    // as a clean result when only near-identity could have been found.
    candidateDetail.mockResolvedValue(
      detail({ similarity: similarity({ matches: [], baseline_applied: false }) }),
    );
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(
      await screen.findByText(/a partial copy would not show here/),
    ).toBeInTheDocument();
  });

  it("flags a match found without a parser as weaker", async () => {
    candidateDetail.mockResolvedValue(
      detail({
        similarity: similarity({
          matches: [
            {
              attempt_id: "at1",
              other_attempt_id: "at9",
              question_id: "q1",
              similarity: 0.97,
              shared_hashes: 25,
              assistant_explains: false,
              structural: false,
              notable: true,
            },
          ],
        }),
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(await screen.findByText(/compares tokens rather than structure/)).toBeInTheDocument();
  });

  it("carries the caveats, so the number never stands alone", async () => {
    candidateDetail.mockResolvedValue(detail({ similarity: similarity() }));
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(
      await screen.findByText(/cannot say which of the two wrote it first/),
    ).toBeInTheDocument();
    expect(screen.getByText(/renaming variables does not lower it/)).toBeInTheDocument();
  });
});

/**
 * The defence column and drawer section.
 *
 * The panel's own copy already told reviewers to read the AI share against
 * "the defence score above" -- for a while there was no such score anywhere
 * in this file. These cover the column that now carries it, and the five
 * states it must keep apart.
 */
function defence(overrides: Record<string, unknown> = {}) {
  return {
    required: true,
    status: "completed",
    defence_score: 74,
    grounding_score: 81,
    asked: 3,
    answered: 3,
    late: false,
    used_fallback_questions: false,
    grounding_concern: false,
    ...overrides,
  };
}

describe("the defence column", () => {
  it("shows a dash when the assessment never asked", async () => {
    candidates.mockResolvedValue([row({ defence: defence({ required: false, status: "not_required" }) })]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Defence")).toHaveTextContent("—");
  });

  it("keeps an unfinished defence apart from a refusal", async () => {
    // One is a closed tab, the other is a decision. A reviewer reads them
    // very differently and the panel must not collapse them.
    candidates.mockResolvedValue([row({ defence: defence({ status: "pending" }) })]);
    const { unmount } = renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Defence")).toHaveTextContent("Not done");
    unmount();

    candidates.mockResolvedValue([row({ defence: defence({ status: "skipped" }) })]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Defence")).toHaveTextContent("Skipped");
  });

  it("flags an explanation that did not match the submitted code", async () => {
    candidates.mockResolvedValue([
      row({ defence: defence({ grounding_score: 32, grounding_concern: true }) }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Defence")).toHaveTextContent("74");
    expect(cellUnder("Defence")).toHaveTextContent("off-code");
  });

  it("says nothing to defend rather than printing a score of nothing", async () => {
    candidates.mockResolvedValue([row({ defence: defence({ status: "not_applicable" }) })]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Defence")).toHaveTextContent("Nothing to defend");
  });
});

describe("the defence in the drawer", () => {
  it("prints the answers under the score", async () => {
    // A grounding score with nothing beneath it is a judgement a reviewer
    // cannot check, and this is the one signal in the drawer that is about
    // what a person said rather than what a browser recorded.
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        defence: {
          ...defence({ grounding_score: 38, grounding_concern: true }),
          results: [
            {
              question: "Why a dict for `seen`?",
              focus: "design_choice",
              looking_for: "Names the constant-time lookup.",
              answered: true,
              answer: "It keeps the values in a sorted array.",
              channel: "spoken",
              technical: 65,
              grounding: 38,
              feedback: "Fluent, but describes a different structure.",
              contradictions: ["Said sorted array; the code uses a dict."],
            },
          ],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    expect(await screen.findByText(/Explaining their own code/)).toBeInTheDocument();
    expect(screen.getByText(/Why a dict for/)).toBeInTheDocument();
    expect(screen.getByText(/It keeps the values in a sorted array/)).toBeInTheDocument();
    expect(screen.getByText(/Said sorted array; the code uses a dict/)).toBeInTheDocument();
    expect(screen.getByText(/Looking for: Names the constant-time lookup/)).toBeInTheDocument();

    // The warning is hedged on purpose. Nerves, a second language and a bad
    // transcript all look exactly like this.
    expect(
      screen.getByText(/nerves, a second language and a poor transcript all look like this/i),
    ).toBeInTheDocument();
    // And it says out loud that this is not an integrity signal.
    expect(
      screen.getByText(/competence signal, not a dishonesty one/i),
    ).toBeInTheDocument();
  });

  it("renders nothing for an assessment that never asked", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ defence: defence({ required: false, status: "not_required" }) }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.queryByText(/Explaining their own code/)).not.toBeInTheDocument();
  });
});

/**
 * Scoping to one assessment, and sorting.
 *
 * The Matches column shipped working, tested, and unreachable: similarity is
 * computed per assessment, the panel called `candidates()` with no argument
 * ever, and there was no selector. Every candidate rendered a dash, with a
 * tooltip telling the reviewer to pick an assessment and nothing to pick it
 * with.
 *
 * Sorting has its own trap, the same one the cells were built to avoid: a
 * key that treats "nobody looked" as zero puts every unmonitored candidate
 * at the clean end of a list a recruiter is reading as a ranking.
 */
describe("scoping to one assessment", () => {
  it("asks for the whole org by default", async () => {
    candidates.mockResolvedValue([
      row({ assessment_id: "as1" }),
      row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as2" }),
    ]);
    renderPage();
    await screen.findByText("dana");

    expect(candidates).toHaveBeenCalledWith(undefined);
    expect(screen.getByText(/Pick one to compare submissions/)).toBeInTheDocument();
  });

  it("refetches scoped to the assessment that was chosen", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ assessment_id: "as1" }),
      row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as2" }),
    ]);
    renderPage();
    await screen.findByText("dana");

    await user.selectOptions(screen.getByLabelText("Assessment"), "as2");

    // The whole point: the backend only compares submissions within one
    // assessment, so this parameter is what switches the column on.
    await waitFor(() => expect(candidates).toHaveBeenLastCalledWith("as2"));
    expect(screen.queryByText(/Pick one to compare submissions/)).not.toBeInTheDocument();
  });

  it("scopes itself when every row is the same assessment", async () => {
    // "All" and that assessment are the same view, so leaving the Matches
    // column switched off withholds a feature for no reason.
    candidates.mockResolvedValue([
      row({ assessment_id: "as1" }),
      row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as1" }),
    ]);
    renderPage();
    await screen.findByText("dana");

    await waitFor(() => expect(candidates).toHaveBeenLastCalledWith("as1"));
  });

  it("does not override a choice of All", async () => {
    // The sequence that matters, and the only one where the auto-scope and
    // the recruiter actually disagree: two assessments on screen (so nothing
    // is scoped automatically), they pick one, then they widen back to All —
    // at which point the rows on screen are all one assessment again, and an
    // unguarded auto-scope would immediately snap their choice back.
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ assessment_id: "as1" }),
      row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as2" }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(candidates).toHaveBeenLastCalledWith(undefined);

    candidates.mockResolvedValue([row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as2" })]);
    await user.selectOptions(screen.getByLabelText("Assessment"), "as2");
    await waitFor(() => expect(candidates).toHaveBeenLastCalledWith("as2"));

    await user.selectOptions(screen.getByLabelText("Assessment"), "");
    await waitFor(() => expect(candidates).toHaveBeenLastCalledWith(undefined));

    await new Promise((r) => setTimeout(r, 50));
    expect(candidates).toHaveBeenLastCalledWith(undefined);
    expect((screen.getByLabelText("Assessment") as HTMLSelectElement).value).toBe("");
  });

  it("says an empty assessment is empty rather than that nobody has finished", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ assessment_id: "as1" }),
      row({ attempt_id: "at2", candidate_username: "sam", assessment_id: "as2" }),
    ]);
    renderPage();
    await screen.findByText("dana");

    candidates.mockResolvedValue([]);
    await user.selectOptions(screen.getByLabelText("Assessment"), "as2");

    expect(await screen.findByText(/No submissions for this assessment/)).toBeInTheDocument();
    // The description is the half that carries the way out. A title alone
    // still leaves a recruiter staring at a filter they did not know was on.
    expect(
      screen.getByText(/Choose another assessment, or All, above/),
    ).toBeInTheDocument();
  });
});

describe("sorting the queue", () => {
  const names = () =>
    screen.getAllByRole("row").slice(1).map((r) => r.querySelector("td")?.textContent);

  it("puts the newest submission at the top", async () => {
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "old", submitted_at: "2026-01-01T00:00:00Z" }),
      row({ attempt_id: "b", candidate_username: "new", submitted_at: "2026-06-01T00:00:00Z" }),
    ]);
    renderPage();
    await screen.findByText("old");

    expect(names()).toEqual(["new", "old"]);
  });

  it("reverses when the same column is clicked again", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "low", overall_score: 30 }),
      row({ attempt_id: "b", candidate_username: "high", overall_score: 90 }),
    ]);
    renderPage();
    await screen.findByText("low");

    await user.click(screen.getByRole("button", { name: /score/i }));
    expect(names()).toEqual(["high", "low"]);

    await user.click(screen.getByRole("button", { name: /score/i }));
    expect(names()).toEqual(["low", "high"]);
  });

  it("keeps unmeasured candidates off the scale, in both directions", async () => {
    // The trap. Sorting ascending by AI use with null coerced to zero would
    // float every candidate nobody measured to the top of a list a recruiter
    // reads as "wrote it themselves".
    const user = userEvent.setup();
    const usage = (over: Record<string, unknown>) => ({
      available: true, used: true, total_turns: 2, overall_agent_share: 0.5,
      notable: false, by_mode: {}, redactions: 0, per_question: [], ...over,
    });
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "unmeasured", ai_usage: usage({ available: false, used: false, overall_agent_share: null }) }),
      row({ attempt_id: "b", candidate_username: "declined", ai_usage: usage({ used: false, overall_agent_share: null }) }),
      row({ attempt_id: "c", candidate_username: "heavy", ai_usage: usage({ overall_agent_share: 0.9 }) }),
      // Used the assistant, but the share could not be computed. Known to
      // have taken help by an unknown amount is genuinely off this scale,
      // and must not be filed next to the candidate who declined it.
      row({ attempt_id: "d", candidate_username: "unknown-share", ai_usage: usage({ overall_agent_share: null }) }),
    ]);
    renderPage();
    await screen.findByText("heavy");

    await user.click(screen.getByRole("button", { name: /ai use/i }));
    expect(names()).toEqual(["heavy", "declined", "unmeasured", "unknown-share"]);

    await user.click(screen.getByRole("button", { name: /ai use/i }));
    // Reversed — and both unmeasured rows are still last, because they are
    // not on the scale rather than at the bottom of it.
    expect(names().slice(0, 2)).toEqual(["declined", "heavy"]);
    expect(names().slice(2).sort()).toEqual(["unknown-share", "unmeasured"]);
  });

  it("does not rank an unmonitored attempt as the cleanest", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "unwatched", integrity: integrity({ assessed: false, level: "none" }) }),
      row({ attempt_id: "b", candidate_username: "clean", integrity: integrity({ assessed: true, level: "none" }) }),
      row({ attempt_id: "c", candidate_username: "flagged", integrity: integrity({ assessed: true, level: "high" }) }),
    ]);
    renderPage();
    await screen.findByText("clean");

    await user.click(screen.getByRole("button", { name: /integrity/i }));
    expect(names()).toEqual(["flagged", "clean", "unwatched"]);

    await user.click(screen.getByRole("button", { name: /integrity/i }));
    expect(names()).toEqual(["clean", "flagged", "unwatched"]);
  });

  it("announces the sort to a screen reader", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("dana");

    await user.click(screen.getByRole("button", { name: /^candidate$/i }));
    const header = screen.getByRole("columnheader", { name: /candidate/i });
    expect(header).toHaveAttribute("aria-sort", "ascending");

    await user.click(screen.getByRole("button", { name: /^candidate$/i }));
    expect(header).toHaveAttribute("aria-sort", "descending");
  });
});

describe("where a score sits among the others", () => {
  const names = () =>
    screen.getAllByRole("row").slice(1).map((r) => r.querySelector("td")?.textContent);

  function standing(overrides: Record<string, unknown> = {}) {
    return {
      compared: true,
      cohort_size: 9,
      percentile: 68.4,
      rank: 3,
      median: 61,
      thin: false,
      ...overrides,
    };
  }

  it("shows the rank with its denominator, not a bare percentile", async () => {
    candidates.mockResolvedValue([row({ benchmark: standing() })]);
    renderPage();
    await screen.findByText("dana");
    // "68th percentile" invites a reader to imagine a cohort of hundreds.
    // "3 of 9" is what the panel actually knows.
    expect(cellUnder("Standing")).toHaveTextContent("3 of 9");
    expect(cellUnder("Standing")).toHaveTextContent("68th pct");
  });

  it("says a thin cohort is thin instead of quoting a percentile from it", async () => {
    candidates.mockResolvedValue([
      row({ benchmark: standing({ cohort_size: 3, percentile: 83.3, rank: 1, thin: true }) }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Standing")).toHaveTextContent("1 of 3");
    expect(cellUnder("Standing")).toHaveTextContent(/too few to rank/i);
    expect(cellUnder("Standing")).not.toHaveTextContent(/pct/);
  });

  it("shows a dash when there was nobody to compare against", async () => {
    candidates.mockResolvedValue([
      row({ benchmark: { compared: false, cohort_size: 0, percentile: null, rank: null, median: null, thin: false } }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Standing")).toHaveTextContent("—");
    expect(screen.queryByTestId("standing-cell")).not.toBeInTheDocument();
  });

  it("shows a dash on a response that predates the column", async () => {
    candidates.mockResolvedValue([row({ benchmark: undefined })]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Standing")).toHaveTextContent("—");
  });

  it("sorts by percentile, and keeps the uncompared off the scale", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "middling", benchmark: standing({ percentile: 50 }) }),
      row({ attempt_id: "b", candidate_username: "top", benchmark: standing({ percentile: 94 }) }),
      row({ attempt_id: "c", candidate_username: "uncompared", benchmark: { compared: false, cohort_size: 0, percentile: null, rank: null, median: null, thin: false } }),
      row({ attempt_id: "d", candidate_username: "bottom", benchmark: standing({ percentile: 11 }) }),
    ]);
    renderPage();
    await screen.findByText("top");

    await user.click(screen.getByRole("button", { name: /standing/i }));
    expect(names()).toEqual(["top", "middling", "bottom", "uncompared"]);

    await user.click(screen.getByRole("button", { name: /standing/i }));
    // Reversed -- and the uncompared row is still last. It has no cohort
    // behind it, so sorting it to the bottom would read as a bad result.
    expect(names()).toEqual(["bottom", "middling", "top", "uncompared"]);
  });

  it("puts the distribution behind the number in the drawer", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([row({ benchmark: standing() })]);
    candidateDetail.mockResolvedValue(
      detail({
        benchmark: {
          ...standing(),
          distribution: [
            { from: 0, to: 50, count: 2 },
            { from: 50, to: 100, count: 7 },
          ],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    const panel = within(screen.getByTestId("drawer-standing"));
    expect(panel.getByText(/ahead of about 68%/i)).toBeInTheDocument();
    expect(panel.getByText(/middle score is 61/i)).toBeInTheDocument();
    expect(panel.getByRole("img", { name: /distribution across 9 submissions/i })).toBeInTheDocument();
  });

  it("marks the bucket this candidate is in, including a perfect score", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        attempt: { id: "at1", candidate_username: "dana", overall_score: 100, scoring: { per_question: [] } },
        benchmark: {
          ...standing(),
          distribution: [
            { from: 0, to: 50, count: 2 },
            { from: 50, to: 100, count: 7 },
          ],
        },
      }),
    );
    renderPage();
    await openDrawer(user);

    const bars = screen.getAllByTestId("score-bucket");
    // A perfect score belongs to the top bucket, not to a nonexistent one
    // past the end -- the same edge the backend's bucketing has to handle.
    expect(bars.map((b) => b.getAttribute("data-current"))).toEqual(["false", "true"]);
  });

  it("says a thin drawer cohort is thin rather than quoting a percentile", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ benchmark: standing({ cohort_size: 3, rank: 1, thin: true, distribution: [] }) }),
    );
    renderPage();
    await openDrawer(user);

    const panel = within(screen.getByTestId("drawer-standing"));
    expect(panel.getByText(/only 3 scored submissions/i)).toBeInTheDocument();
    expect(panel.queryByText(/ahead of about/i)).not.toBeInTheDocument();
  });

  it("leaves the drawer section out when nobody was compared", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ benchmark: { compared: false, cohort_size: 0, percentile: null, rank: null, median: null, thin: false, distribution: [] } }),
    );
    renderPage();
    await openDrawer(user);
    expect(screen.queryByTestId("drawer-standing")).not.toBeInTheDocument();
  });
});

describe("several opinions on one candidate", () => {
  const names = () =>
    screen.getAllByRole("row").slice(1).map((r) => r.querySelector("td")?.textContent);

  function summary(over: Record<string, unknown> = {}) {
    return {
      count: 2,
      verdicts: { advance: 1, reject: 1 },
      agreement: "split",
      criteria: [
        { name: "Role fit", ratings: [1, 4], unrated: 0, low: 1, high: 4, disputed: true },
        { name: "Code quality", ratings: [3], unrated: 1, low: 3, high: 3, disputed: false },
      ],
      ...over,
    };
  }

  function reviewBlock(over: Record<string, unknown> = {}) {
    return {
      mine: null,
      others: [],
      others_count: 0,
      withheld: false,
      summary: null,
      criteria: ["Role fit", "Code quality"],
      rating_labels: { "1": "Strong no", "2": "No", "3": "Yes", "4": "Strong yes" },
      ...over,
    };
  }

  it("shows how many reviewed it and whether they agree", async () => {
    candidates.mockResolvedValue([row({ review: summary() })]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Reviews")).toHaveTextContent("2");
    expect(cellUnder("Reviews")).toHaveTextContent("split");
  });

  it("never calls a lone review a consensus", async () => {
    candidates.mockResolvedValue([
      row({ review: summary({ count: 1, verdicts: { advance: 1 }, agreement: "single" }) }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Reviews")).toHaveTextContent("1 review");
    expect(cellUnder("Reviews")).not.toHaveTextContent(/agreed|unanimous/i);
  });

  it("distinguishes agreeing on the next step from agreeing at all", async () => {
    candidates.mockResolvedValue([
      row({
        review: summary({
          verdicts: { advance: 1, schedule_live: 1 },
          agreement: "leaning",
        }),
      }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Reviews")).toHaveTextContent(/next step differs/i);
    expect(cellUnder("Reviews")).not.toHaveTextContent(/split/i);
  });

  it("shows a dash when nobody has reviewed it", async () => {
    candidates.mockResolvedValue([
      row({ review: { count: 0, verdicts: {}, agreement: "none", criteria: [] } }),
    ]);
    renderPage();
    await screen.findByText("dana");
    expect(cellUnder("Reviews")).toHaveTextContent("—");
    expect(screen.queryByTestId("review-cell")).not.toBeInTheDocument();
  });

  it("sorts contested candidates to the top and unreviewed off the scale", async () => {
    const user = userEvent.setup();
    candidates.mockResolvedValue([
      row({ attempt_id: "a", candidate_username: "agreed", review: summary({ count: 3, agreement: "unanimous" }) }),
      row({ attempt_id: "b", candidate_username: "contested", review: summary({ count: 2, agreement: "split" }) }),
      row({ attempt_id: "c", candidate_username: "unreviewed", review: { count: 0, verdicts: {}, agreement: "none", criteria: [] } }),
    ]);
    renderPage();
    await screen.findByText("contested");

    await user.click(screen.getByRole("button", { name: /reviews/i }));
    // The reason to sort this column is to find the arguments somebody has
    // to settle, so a split outranks a larger agreement.
    expect(names()).toEqual(["contested", "agreed", "unreviewed"]);

    await user.click(screen.getByRole("button", { name: /reviews/i }));
    // Reversed -- and unreviewed is still last, because it is unmeasured
    // rather than the least contentious.
    expect(names()).toEqual(["agreed", "contested", "unreviewed"]);
  });

  it("withholds other reviews until yours is filed, and says so", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ review: reviewBlock({ others_count: 2, withheld: true }) }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByTestId("withheld")).toHaveTextContent(/2 other reviews on file/i);
    expect(screen.getByTestId("withheld")).toHaveTextContent(
      /reading someone else's first changes what you write/i,
    );
    expect(screen.queryByTestId("other-reviews")).not.toBeInTheDocument();
  });

  it("says nothing about withholding when nobody else has looked", async () => {
    const user = userEvent.setup();
    // The scorecard has to be ON SCREEN for this to mean anything -- an
    // earlier version of this test used a fixture with no review block at
    // all, so it passed because the whole component was absent.
    candidateDetail.mockResolvedValue(
      detail({ review: reviewBlock({ others_count: 0, withheld: false }) }),
    );
    renderPage();
    await openDrawer(user);

    expect(screen.getByTestId("scorecard")).toBeInTheDocument();
    // A line saying something is hidden would imply an opinion exists that
    // is being kept from the reader.
    expect(screen.queryByTestId("withheld")).not.toBeInTheDocument();
  });

  it("shows the others once yours is in, with the spread and not a mean", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        review: reviewBlock({
          mine: { reviewer_id: "e1", reviewer_username: "recruiter", verdict: "advance", ratings: { "Role fit": 4 }, note: null },
          others: [
            { reviewer_id: "e2", reviewer_username: "sam", verdict: "reject", ratings: { "Role fit": 1 }, note: "struggled on the follow-up" },
          ],
          others_count: 1,
          withheld: false,
          summary: summary(),
        }),
      }),
    );
    renderPage();
    await openDrawer(user);

    const others = within(screen.getByTestId("other-reviews"));
    expect(others.getByText("sam")).toBeInTheDocument();
    expect(others.getByText(/struggled on the follow-up/)).toBeInTheDocument();
    expect(others.getByText(/1 advance · 1 reject/)).toBeInTheDocument();
    // The ratings themselves, not an average of them.
    expect(others.getByText(/Role fit: 1, 4/)).toBeInTheDocument();
    expect(others.getByText(/reviewers disagree/i)).toBeInTheDocument();
    expect(others.getByText(/1 did not rate it/i)).toBeInTheDocument();
  });

  it("files a review with the ratings and verdict that were picked", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(detail({ review: reviewBlock() }));
    renderPage();
    await openDrawer(user);

    const card = within(screen.getByTestId("scorecard"));
    await user.click(within(card.getByRole("group", { name: "Role fit" })).getByText("Strong yes"));
    await user.click(within(card.getByRole("group", { name: "Your verdict" })).getByText("Advance"));
    await user.type(card.getByPlaceholderText(/in your own words/i), "clear reasoning");
    await user.click(card.getByRole("button", { name: /file your review/i }));

    await waitFor(() => expect(review).toHaveBeenCalled());
    expect(review).toHaveBeenCalledWith("at1", "advance", { "Role fit": 4 }, "clear reasoning");
  });

  it("will not file a review with no verdict in it", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(detail({ review: reviewBlock() }));
    renderPage();
    await openDrawer(user);

    const card = within(screen.getByTestId("scorecard"));
    await user.click(within(card.getByRole("group", { name: "Role fit" })).getByText("Yes"));
    expect(card.getByRole("button", { name: /file your review/i })).toBeDisabled();
  });

  it("lets a reviewer unrate a criterion they cannot judge", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(detail({ review: reviewBlock() }));
    renderPage();
    await openDrawer(user);

    const card = within(screen.getByTestId("scorecard"));
    const group = within(card.getByRole("group", { name: "Role fit" }));
    await user.click(group.getByText("Yes"));
    expect(group.getByText("Yes")).toHaveAttribute("aria-pressed", "true");
    // Clicking it again clears it. "I did not see enough to say" is a real
    // answer, and a scorecard that cannot express it collects guesses.
    await user.click(group.getByText("Yes"));
    expect(group.getByText("Yes")).toHaveAttribute("aria-pressed", "false");

    await user.click(within(card.getByRole("group", { name: "Your verdict" })).getByText("Reject"));
    await user.click(card.getByRole("button", { name: /file your review/i }));
    await waitFor(() => expect(review).toHaveBeenCalledWith("at1", "reject", {}, undefined));
  });

  it("loads your own review back into the form", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        review: reviewBlock({
          mine: { reviewer_id: "e1", reviewer_username: "recruiter", verdict: "reject", ratings: { "Code quality": 2 }, note: "shaky" },
        }),
      }),
    );
    renderPage();
    await openDrawer(user);

    const card = within(screen.getByTestId("scorecard"));
    expect(card.getByPlaceholderText(/in your own words/i)).toHaveValue("shaky");
    expect(
      within(card.getByRole("group", { name: "Code quality" })).getByText("No"),
    ).toHaveAttribute("aria-pressed", "true");
    expect(card.getByRole("button", { name: /update your review/i })).toBeInTheDocument();
  });

  it("says the hiring decision does not replace the reviews", async () => {
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);
    expect(
      screen.getByText(/Reviews above are internal and are not replaced by it/i),
    ).toBeInTheDocument();
  });
});

describe("blind review", () => {
  it("marks a blinded row and says why, once, above the table", async () => {
    candidates.mockResolvedValue([
      row({ candidate_username: "Candidate 7A3F2B", blinded: true }),
    ]);
    renderPage();
    await screen.findByText("Candidate 7A3F2B");

    expect(screen.getByTestId("blind-notice")).toHaveTextContent(
      /names are hidden.*until you file your own review/i,
    );
    expect(
      screen.getByLabelText(/name hidden until you file your review/i),
    ).toBeInTheDocument();
  });

  it("says nothing when no row is blinded", async () => {
    renderPage();
    await screen.findByText("dana");
    // A standing notice about a rule that is not in force would make every
    // panel in the product look like it was hiding something.
    expect(screen.queryByTestId("blind-notice")).not.toBeInTheDocument();
  });

  it("says nothing when only some rows are blinded and this one is not", async () => {
    candidates.mockResolvedValue([row({ blinded: false })]);
    renderPage();
    await screen.findByText("dana");
    expect(screen.queryByTestId("blind-notice")).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText(/name hidden until you file your review/i),
    ).not.toBeInTheDocument();
  });

  it("marks the drawer too, because that is where the reading happens", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        attempt: {
          id: "at1",
          candidate_username: "Candidate 7A3F2B",
          overall_score: 72,
          scoring: { per_question: [] },
        },
        blinded: true,
      }),
    );
    renderPage();
    await openDrawer(user);
    // Blinding the table and not the drawer would be blinding nothing.
    expect(
      screen.getAllByLabelText(/name hidden until you file your review/i).length,
    ).toBeGreaterThan(0);
  });
});

describe("a permission that records nothing", () => {
  it("says so, rather than leaving it out of the not-covered list", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({
        integrity: integrity({
          assessed: true,
          not_monitored: ["require_mic"],
          unrecorded: ["require_screen_share"],
        }),
      }),
    );
    renderPage();
    await openDrawer(user);

    const note = screen.getByTestId("integrity-unrecorded");
    expect(note).toHaveTextContent(/screen sharing/i);
    expect(note).toHaveTextContent(/nothing is recorded from it/i);
    // The reading it exists to prevent: "not covered: mic" implying screen
    // sharing WAS covered.
    expect(note).toHaveTextContent(/treat it as not covered/i);
  });

  it("says nothing when every permission asked for does record", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ integrity: integrity({ assessed: true, unrecorded: [] }) }),
    );
    renderPage();
    await openDrawer(user);
    expect(screen.queryByTestId("integrity-unrecorded")).not.toBeInTheDocument();
  });

  it("says nothing on a response that predates the field", async () => {
    const user = userEvent.setup();
    candidateDetail.mockResolvedValue(
      detail({ integrity: integrity({ assessed: true }) }),
    );
    renderPage();
    await openDrawer(user);
    expect(screen.queryByTestId("integrity-unrecorded")).not.toBeInTheDocument();
  });
});
