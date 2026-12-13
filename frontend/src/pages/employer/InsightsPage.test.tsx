/**
 * InsightsPage behaviour tests.
 * Location: frontend/src/pages/employer/InsightsPage.test.tsx
 *
 * An aggregate hides the rows it was computed over, which is what makes one
 * easy to misread. So almost everything asserted here is a refusal rather
 * than a calculation:
 *
 *   * an attempt nobody was watching is reported as unmonitored, never as
 *     clean, and never inside the monitored denominator;
 *   * an assessment that never asked for a defence contributes nothing,
 *     rather than appearing as a candidate who would not explain themselves;
 *   * no rate is shown without the count it was computed over, and a rate
 *     with nothing to divide by is shown as "—" rather than 0%;
 *   * there is no pass rate anywhere, because nothing in this product
 *     defines a passing score.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import InsightsPage, { FunnelRow } from "./InsightsPage";
import { ThemeProvider } from "../../theme/ThemeProvider";

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const analytics = vi.fn();
const listAssessments = vi.fn();
// The page embeds the audit log, which calls this. Left unmocked it is
// undefined, the call throws, and the embedded log quietly renders its error
// state while every assertion in this file still passes -- a mock gap that
// hides a real screen.
const auditLog = vi.fn();
vi.mock("../../api/platform", () => ({
  recruiterApi: {
    analytics: (...a: unknown[]) => analytics(...a),
    audit: (...a: unknown[]) => auditLog(...a),
  },
  assessmentApi: { list: (...a: unknown[]) => listAssessments(...a) },
}));

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({
    user: { id: "e1", username: "recruiter", role: "employer_admin" },
    logout: vi.fn(),
  }),
}));

function report(over: Record<string, unknown> = {}) {
  return {
    scope: { assessment_id: null, assessment_title: null, assessments: 2 },
    totals: { invited: 20, started: 14, submitted: 12, reviewed: 5, expired: 2 },
    outcomes: {
      advance: 3,
      schedule_live: 0,
      reject: 2,
      pending: 7,
      decided: 5,
      advance_rate: 60,
    },
    scores: {
      scored: 11,
      unscored: 1,
      median: 68,
      lowest: 22,
      highest: 94,
      distribution: Array.from({ length: 10 }, (_, i) => ({
        from: i * 10,
        to: (i + 1) * 10,
        count: i === 6 ? 5 : 1,
      })),
    },
    integrity: {
      monitored: 9,
      not_monitored: 3,
      levels: { none: 6, low: 1, medium: 1, high: 1 },
      flagged: 2,
      signals: [
        { type: "multi_face_detected", attempts: 1, share: 11.1 },
        { type: "tab_switch", attempts: 4, share: 44.4 },
      ],
    },
    defence: {
      asked: 8,
      statuses: { completed: 6, skipped: 1, pending: 1 },
      graded: 5,
      median_score: 71,
      off_code: 2,
    },
    ...over,
  };
}

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <InsightsPage />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  listAssessments.mockResolvedValue([
    { id: "as1", title: "SDE Intern" },
    { id: "as2", title: "Backend Screen" },
  ]);
  analytics.mockResolvedValue(report());
  auditLog.mockResolvedValue({ entries: [], total: 0, actions: [] });
});

describe("the activity log", () => {
  it("is on the page, because the question it answers is the one being asked", async () => {
    auditLog.mockResolvedValue({
      entries: [
        {
          org_id: "o1",
          actor_id: "e1",
          actor_username: "dana",
          action: "assessment.published",
          description: "published an assessment",
          target_type: "assessment",
          target_id: "as1",
          detail: {},
          at: "2026-02-01T09:30:00Z",
        },
      ],
      total: 1,
      actions: ["assessment.published"],
    });
    renderPage();
    expect(await screen.findByTestId("audit-log")).toBeInTheDocument();
    expect(screen.getByText("published an assessment")).toBeInTheDocument();
  });
});

describe("the headline figures", () => {
  it("shows every count with the thing it is a count of", async () => {
    renderPage();
    await screen.findByText("Awaiting a decision");
    expect(screen.getByText(/of 20 invited/)).toBeInTheDocument();
    expect(screen.getByText(/2 ran out of time/)).toBeInTheDocument();
    expect(screen.getByText("over 11 scored · 1 unscored")).toBeInTheDocument();
    expect(screen.getByText(/of the 5 people reviewed/)).toBeInTheDocument();
    expect(screen.getByText("5 decided so far")).toBeInTheDocument();
  });

  it("never reports a pass rate, because nothing defines one", async () => {
    renderPage();
    await screen.findByText("Awaiting a decision");
    expect(screen.queryByText(/pass rate/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/passed/i)).not.toBeInTheDocument();
  });

  it("shows a dash rather than 0% when nobody has been reviewed", async () => {
    analytics.mockResolvedValue(
      report({
        outcomes: { advance: 0, schedule_live: 0, reject: 0, pending: 12, decided: 0, advance_rate: null },
      }),
    );
    renderPage();
    await screen.findByText("Advanced");
    expect(screen.getByText(/no decisions to divide by/i)).toBeInTheDocument();
    expect(screen.queryByText("0%")).not.toBeInTheDocument();
  });

  it("shows a dash rather than a median of nothing", async () => {
    analytics.mockResolvedValue(
      report({
        scores: { scored: 0, unscored: 3, median: null, lowest: null, highest: null, distribution: [] },
      }),
    );
    renderPage();
    await screen.findByText("Median score");
    expect(screen.getByText(/nothing scored yet/i)).toBeInTheDocument();
    expect(screen.getByText(/nothing has been scored yet/i)).toBeInTheDocument();
  });
});

describe("the funnel", () => {
  it("draws every stage", async () => {
    renderPage();
    await screen.findByTestId("funnel-invited");
    for (const stage of ["invited", "started", "submitted", "reviewed"]) {
      expect(screen.getByTestId(`funnel-${stage}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("funnel-submitted")).toHaveTextContent("2 expired");
  });

  it("scales every stage against the same maximum", async () => {
    renderPage();
    const reviewed = await screen.findByTestId("funnel-reviewed");
    // 5 of the widest stage, which is the 20 invited -- not 5 of the 14 who
    // started. Each bar has to be readable against the same baseline or the
    // drop-off between them is a drawing rather than a measurement.
    expect(within(reviewed).getByTestId("funnel-bar").style.width).toBe("25%");
  });

  it("clamps a bar whose count exceeds the scale it was given", () => {
    // The page always passes the maximum, so this cannot fire there. It is
    // the component defending its own prop contract, and a defence nothing
    // exercises is a defence nobody knows is gone.
    render(<FunnelRow label="Started" count={9} of={2} />);
    expect(screen.getByTestId("funnel-bar").style.width).toBe("100%");
  });

  it("scales a stage that exceeds the one above it rather than overflowing", async () => {
    // An attempt whose assignment row was deleted still happened. Scaling
    // against the stage above would send the bar past its own track.
    analytics.mockResolvedValue(
      report({ totals: { invited: 1, started: 9, submitted: 9, reviewed: 0, expired: 0 } }),
    );
    renderPage();
    const started = await screen.findByTestId("funnel-started");
    expect(within(started).getByTestId("funnel-bar").style.width).toBe("100%");
    // And the shorter stage is scaled against the same maximum, not its own.
    const invited = screen.getByTestId("funnel-invited");
    expect(within(invited).getByTestId("funnel-bar").style.width).toBe("11.11111111111111%");
  });
});

describe("integrity", () => {
  it("keeps unmonitored attempts out of the monitored denominator", async () => {
    renderPage();
    await screen.findByTestId("insights-integrity");
    expect(screen.getByText(/2 of 9 monitored attempts/i)).toBeInTheDocument();
    expect(screen.getByText(/a further 3 had no proctoring/i)).toBeInTheDocument();
    expect(screen.getByText(/not monitored is not the same as clean/i)).toBeInTheDocument();
  });

  it("says so plainly when nothing was monitored at all", async () => {
    analytics.mockResolvedValue(
      report({
        integrity: {
          monitored: 0,
          not_monitored: 12,
          levels: { none: 0, low: 0, medium: 0, high: 0 },
          flagged: 0,
          signals: [],
        },
      }),
    );
    renderPage();
    await screen.findByTestId("insights-integrity");
    expect(screen.getByText(/none of these 12 attempts had proctoring/i)).toBeInTheDocument();
    expect(screen.getByText(/not the same as a clean result/i)).toBeInTheDocument();
  });

  it("labels each signal and shows its denominator", async () => {
    renderPage();
    await screen.findByTestId("insights-integrity");
    expect(screen.getByText("Multiple faces")).toBeInTheDocument();
    expect(screen.getByText("Tab switch")).toBeInTheDocument();
    expect(screen.getByText("4 of 9")).toBeInTheDocument();
  });

  it("says a row is attempts, not events", async () => {
    renderPage();
    await screen.findByTestId("insights-integrity");
    expect(
      screen.getByText(/not how many times it fired/i),
    ).toBeInTheDocument();
  });
});

describe("the defence", () => {
  it("reports the graded count as the median's denominator", async () => {
    renderPage();
    await screen.findByTestId("insights-defence");
    expect(screen.getByText(/median 71 over 5 graded, of 8 asked/i)).toBeInTheDocument();
  });

  it("says nothing was asked rather than showing zeroes", async () => {
    analytics.mockResolvedValue(
      report({
        defence: { asked: 0, statuses: {}, graded: 0, median_score: null, off_code: 0 },
      }),
    );
    renderPage();
    await screen.findByTestId("insights-defence");
    expect(
      screen.getByText(/none of these assessments asked candidates to account/i),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("insights-off-code")).not.toBeInTheDocument();
  });

  it("surfaces off-code explanations as a prompt, not a verdict", async () => {
    renderPage();
    const note = await screen.findByTestId("insights-off-code");
    expect(note).toHaveTextContent(/2 explanations did not match/i);
    expect(note).toHaveTextContent(/a prompt, not a verdict/i);
  });

  it("does not claim a median when nothing was graded", async () => {
    analytics.mockResolvedValue(
      report({
        defence: { asked: 4, statuses: { pending: 4 }, graded: 0, median_score: null, off_code: 0 },
      }),
    );
    renderPage();
    await screen.findByTestId("insights-defence");
    expect(screen.getByText(/asked of 4, none graded yet/i)).toBeInTheDocument();
  });
});

describe("scoping", () => {
  it("warns that an unfiltered page mixes scales", async () => {
    renderPage();
    const scope = await screen.findByTestId("insights-scope");
    expect(scope).toHaveTextContent(/across 2 assessments/i);
    expect(scope).toHaveTextContent(/different scales/i);
  });

  it("names the assessment when filtered, and drops the warning", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("insights-scope");

    analytics.mockResolvedValue(
      report({ scope: { assessment_id: "as1", assessment_title: "SDE Intern", assessments: 1 } }),
    );
    await user.selectOptions(await screen.findByLabelText("Assessment"), "as1");

    await waitFor(() => expect(analytics).toHaveBeenLastCalledWith("as1"));
    const scope = screen.getByTestId("insights-scope");
    expect(scope).toHaveTextContent("SDE Intern only.");
    expect(scope).not.toHaveTextContent(/different scales/i);
  });

  it("asks for nothing when showing every assessment", async () => {
    renderPage();
    await waitFor(() => expect(analytics).toHaveBeenCalledWith(undefined));
  });
});

describe("when there is nothing yet", () => {
  it("explains an org with no attempts", async () => {
    analytics.mockResolvedValue(
      report({ totals: { invited: 0, started: 0, submitted: 0, reviewed: 0, expired: 0 } }),
    );
    renderPage();
    expect(await screen.findByText(/nothing to report yet/i)).toBeInTheDocument();
    expect(screen.getByText(/once candidates start the assessments/i)).toBeInTheDocument();
  });

  it("says an empty filter is a filter", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("insights-scope");

    analytics.mockResolvedValue(
      report({
        scope: { assessment_id: "as1", assessment_title: "SDE Intern", assessments: 1 },
        totals: { invited: 3, started: 0, submitted: 0, reviewed: 0, expired: 0 },
      }),
    );
    await user.selectOptions(await screen.findByLabelText("Assessment"), "as1");

    expect(await screen.findByText(/nobody has started this assessment/i)).toBeInTheDocument();
  });

  it("offers a retry rather than a blank page when the call fails", async () => {
    analytics.mockRejectedValue(new Error("offline"));
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load your figures/i);
    expect(screen.getByRole("button", { name: /try again/i })).toBeInTheDocument();
  });
});
