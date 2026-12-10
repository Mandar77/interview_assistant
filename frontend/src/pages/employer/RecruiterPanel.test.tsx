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

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const candidates = vi.fn();
const candidateDetail = vi.fn();
const decision = vi.fn();
vi.mock("../../api/platform", () => ({
  recruiterApi: {
    candidates: (...a: unknown[]) => candidates(...a),
    candidateDetail: (...a: unknown[]) => candidateDetail(...a),
    decision: (...a: unknown[]) => decision(...a),
  },
}));

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "e1", username: "recruiter", role: "employer_admin" }, logout: vi.fn() }),
}));

function row(overrides: Record<string, unknown> = {}) {
  return {
    attempt_id: "at1",
    candidate_username: "dana",
    overall_score: 72,
    proctoring_summary: {},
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
 * Scoped deliberately: "Schedule" is also an employer nav item, rendered
 * twice by AppShell (desktop and mobile), so an unscoped query for it would
 * be ambiguous and, worse, could pass by clicking navigation.
 */
async function openDrawer(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Review" }));
  const advance = await screen.findByRole("button", { name: "Advance" });
  return within(advance.parentElement as HTMLElement);
}

beforeEach(() => {
  vi.clearAllMocks();
  candidates.mockResolvedValue([row()]);
  candidateDetail.mockResolvedValue(detail());
  decision.mockResolvedValue({ status: "ok" });
});

describe("the candidate table", () => {
  it("explains the empty panel rather than showing a bare table", async () => {
    candidates.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();
  });

  it("marks a candidate with no proctoring events as clean", async () => {
    renderPage();
    expect(await screen.findByText("Clean")).toBeInTheDocument();
  });

  it("sums flags across every event type", async () => {
    candidates.mockResolvedValue([
      row({ proctoring_summary: { tab_switch: 3, face_lost: 2, paste_blocked: 1 } }),
    ]);
    renderPage();
    // Reporting only the largest type, or only the number of types, would
    // show "3" here instead of "6".
    expect(await screen.findByText("6 flags")).toBeInTheDocument();
    expect(screen.queryByText("Clean")).not.toBeInTheDocument();
  });

  it("says flag in the singular for one", async () => {
    candidates.mockResolvedValue([row({ proctoring_summary: { tab_switch: 1 } })]);
    renderPage();
    expect(await screen.findByText("1 flag")).toBeInTheDocument();
  });

  it("survives a row whose proctoring summary is missing entirely", async () => {
    candidates.mockResolvedValue([row({ proctoring_summary: undefined })]);
    renderPage();
    expect(await screen.findByText("Clean")).toBeInTheDocument();
  });

  it("shows the candidate and their score", async () => {
    renderPage();
    const cells = await screen.findAllByRole("cell");
    expect(cells[0]).toHaveTextContent("dana");
    expect(cells[1]).toHaveTextContent("72/100");
  });
});

describe("the decision drawer", () => {
  it("opens on the candidate that was chosen", async () => {
    const user = userEvent.setup();
    renderPage();
    await openDrawer(user);

    expect(candidateDetail).toHaveBeenCalledWith("at1");
    expect(screen.getByText("SDE Intern")).toBeInTheDocument();
    expect(screen.getByText("8/10")).toBeInTheDocument();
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

describe("the verdict column", () => {
  it("reads as words, not as an enum", async () => {
    candidates.mockResolvedValue([row({ verdict: "pending_review" })]);
    renderPage();
    const cells = await screen.findAllByRole("cell");
    expect(within(cells[3]).getByText("pending review")).toBeInTheDocument();
  });
});
