/**
 * AuditLog behaviour tests.
 * Location: frontend/src/pages/employer/AuditLog.test.tsx
 *
 * Two of these matter more than the rest.
 *
 * The total, because it is the one number an audit log must never get wrong:
 * a page showing 200 of 4,000 that reports "200 entries" tells a reader the
 * log is 200 long, and an incomplete record that looks complete is worse
 * than an obviously partial one.
 *
 * And the filter's options, because they are built from what is actually
 * present. A dropdown of everything the backend knows about would offer
 * twelve choices, eleven returning nothing, leaving a reader unsure whether
 * they mis-filtered or whether it genuinely never happened.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AuditLog from "./AuditLog";
import { ThemeProvider } from "../../theme/ThemeProvider";

const audit = vi.fn();
vi.mock("../../api/platform", () => ({
  recruiterApi: { audit: (...a: unknown[]) => audit(...a) },
}));

function entry(over: Record<string, unknown> = {}) {
  return {
    org_id: "o1",
    actor_id: "e1",
    actor_username: "dana",
    action: "decision.recorded",
    description: "recorded a decision",
    target_type: "attempt",
    target_id: "at1",
    detail: { verdict: "advance" },
    at: "2026-02-01T09:30:00Z",
    ...over,
  };
}

function listing(over: Record<string, unknown> = {}) {
  return {
    entries: [entry()],
    total: 1,
    actions: ["decision.recorded", "assessment.published"],
    ...over,
  };
}

function renderLog() {
  return render(
    <ThemeProvider>
      <AuditLog />
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  audit.mockResolvedValue(listing());
});

describe("reading the log", () => {
  it("says who did what", async () => {
    renderLog();
    const entries = within(await screen.findByTestId("audit-entries"));
    expect(entries.getByText("dana")).toBeInTheDocument();
    expect(entries.getByText("recorded a decision")).toBeInTheDocument();
    expect(entries.getByText(/verdict: advance/)).toBeInTheDocument();
  });

  it("renders an unknown actor without blaming nobody in particular", async () => {
    audit.mockResolvedValue(listing({ entries: [entry({ actor_username: null })] }));
    renderLog();
    expect(await screen.findByText("Someone")).toBeInTheDocument();
  });

  it("renders a list detail as a readable line", async () => {
    audit.mockResolvedValue(
      listing({ entries: [entry({ detail: { fields: ["permissions", "status"] } })] }),
    );
    renderLog();
    expect(await screen.findByText(/fields: permissions, status/)).toBeInTheDocument();
  });

  it("leaves out an empty detail rather than printing an empty line", async () => {
    audit.mockResolvedValue(listing({ entries: [entry({ detail: {} })] }));
    renderLog();
    await screen.findByTestId("audit-entries");
    // The element's absence, not the absence of its text: an empty <p> is
    // invisible to a text query and still a stray blank line on the page.
    expect(screen.queryByTestId("audit-detail")).not.toBeInTheDocument();
  });

  it("drops the empty values out of a mixed detail", async () => {
    audit.mockResolvedValue(
      listing({
        entries: [entry({ detail: { verdict: "advance", note: null, reason: "" } })],
      }),
    );
    renderLog();
    const line = await screen.findByTestId("audit-detail");
    expect(line).toHaveTextContent("verdict: advance");
    // "note: null" and a trailing separator for an empty reason would be
    // noise in the one record somebody reads to reconstruct what happened.
    expect(line).not.toHaveTextContent(/note/);
    expect(line).not.toHaveTextContent(/reason/);
  });
});

describe("the total", () => {
  it("says so plainly when the page is the whole log", async () => {
    renderLog();
    expect(await screen.findByTestId("audit-total")).toHaveTextContent("1 entry.");
  });

  it("says the page is a page when it is", async () => {
    audit.mockResolvedValue(listing({ entries: [entry(), entry()], total: 4000 }));
    renderLog();
    // "2 entries" here would tell a reader the log is 2 long, which is the
    // one number an audit log must never get wrong.
    expect(await screen.findByTestId("audit-total")).toHaveTextContent(
      "Showing the most recent 2 of 4000.",
    );
  });
});

describe("filtering", () => {
  it("offers only the actions that are actually present", async () => {
    renderLog();
    const select = await screen.findByLabelText("Action");
    const options = within(select).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["All activity", "decision.recorded", "assessment.published"]);
  });

  it("does not offer a filter with nothing to filter between", async () => {
    audit.mockResolvedValue(listing({ actions: ["decision.recorded"] }));
    renderLog();
    await screen.findByTestId("audit-entries");
    // One kind of event is not a choice, and a dropdown of one is furniture.
    expect(screen.queryByLabelText("Action")).not.toBeInTheDocument();
  });

  it("sends the chosen action to the API", async () => {
    const user = userEvent.setup();
    renderLog();
    await user.selectOptions(await screen.findByLabelText("Action"), "decision.recorded");
    await waitFor(() =>
      expect(audit).toHaveBeenLastCalledWith({ action: "decision.recorded", limit: 200 }),
    );
  });

  it("asks for everything when no action is chosen", async () => {
    renderLog();
    await waitFor(() => expect(audit).toHaveBeenCalledWith({ action: undefined, limit: 200 }));
  });

  it("says an empty filter is a filter", async () => {
    const user = userEvent.setup();
    renderLog();
    await screen.findByTestId("audit-entries");

    audit.mockResolvedValue(listing({ entries: [], total: 0 }));
    await user.selectOptions(screen.getByLabelText("Action"), "assessment.published");

    expect(await screen.findByText(/nothing of that kind has happened yet/i))
      .toBeInTheDocument();
  });

  it("says an empty log is an empty log", async () => {
    audit.mockResolvedValue(listing({ entries: [], total: 0, actions: [] }));
    renderLog();
    expect(await screen.findByText(/nothing has happened yet/i)).toBeInTheDocument();
  });
});

describe("failure", () => {
  it("reports it rather than showing an empty log", async () => {
    audit.mockRejectedValue(new Error("offline"));
    renderLog();
    // An empty audit log and an unreachable one read identically on screen
    // and mean opposite things.
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load the audit log/i);
    expect(screen.queryByTestId("audit-entries")).not.toBeInTheDocument();
  });
});
