/**
 * The proctoring toggles say what they are set to.
 * Location: frontend/src/pages/employer/AssessmentBuilder.test.tsx
 *
 * This page had no tests, and its permission toggles carried no accessible
 * state: a screen reader announced "Block tab switching" identically whether
 * proctoring was on or off, because the only indication was the colour of a
 * pill. The switches decide whether a candidate is monitored, so "which of
 * these is on" is not a cosmetic question.
 *
 * The convention already existed -- QuestionBank's tag filters and the
 * recruiter's rating buttons both set aria-pressed, both with tests. This
 * panel simply did not follow it.
 *
 * The defence toggle had the opposite problem: role="switch" and aria-checked
 * sat on a decorative <span> INSIDE the button, so an interactive control was
 * nested in an interactive control and the same name was announced twice.
 * State now lives on the thing that takes focus, and the pill is aria-hidden.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";

const { get, update, assignments, resendInvite, remove, navigate } = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  assignments: vi.fn(),
  resendInvite: vi.fn(),
  remove: vi.fn(),
  navigate: vi.fn(),
}));

vi.mock("../../api/platform", () => ({
  assessmentApi: {
    get,
    update,
    assignments,
    resendInvite,
    remove,
    assign: vi.fn(),
    generateFromJd: vi.fn(),
    saveAsTemplate: vi.fn(),
    addFromBank: vi.fn(),
  },
  cultureApi: { summary: vi.fn().mockResolvedValue({}) },
}));

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useParams: () => ({ id: "as-1" }), useNavigate: () => navigate };
});

import AssessmentBuilder from "./AssessmentBuilder";
import { ThemeProvider } from "../../theme/ThemeProvider";

/** The page reads the theme, as every page here does. */
function renderBuilder() {
  return render(
    <ThemeProvider>
      <AssessmentBuilder />
    </ThemeProvider>,
  );
}

function assessment(permissions: Record<string, boolean> = {}) {
  return {
    id: "as-1",
    org_id: "org-1",
    title: "Backend Screen",
    role_title: "Engineer",
    status: "draft",
    sections: [],
    permissions: {
      require_mic: false,
      require_camera: false,
      require_screen_share: false,
      force_fullscreen: false,
      block_tab_switch: false,
      block_copy_paste: false,
      watermark: true,
      allow_ai_assistant: false,
      require_code_defence: false,
      ...permissions,
    },
  };
}

beforeEach(() => {
  get.mockReset();
  update.mockReset();
  get.mockResolvedValue(assessment());
  assignments.mockResolvedValue([]);
  resendInvite.mockReset();
  remove.mockReset();
  navigate.mockReset();
  update.mockImplementation((_id: string, body: Record<string, unknown>) =>
    Promise.resolve({ ...assessment(), ...body }),
  );
  vi.spyOn(window, "alert").mockImplementation(() => {});
});

/** The toggle button for one permission, by its visible label. */
function toggle(label: string) {
  return screen.getByRole("button", { name: new RegExp(label, "i") });
}

describe("the proctoring toggles", () => {
  it("say whether they are on", async () => {
    get.mockResolvedValue(assessment({ block_tab_switch: true }));
    renderBuilder();
    await screen.findByText("Backend Screen");

    // The assertion the old markup could not satisfy: state, not colour.
    expect(toggle("Block tab switching")).toHaveAttribute("aria-pressed", "true");
    expect(toggle("Block copy / paste")).toHaveAttribute("aria-pressed", "false");
  });

  it("change what they say when pressed", async () => {
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    const camera = toggle("Camera");
    expect(camera).toHaveAttribute("aria-pressed", "false");
    await user.click(camera);

    await waitFor(() =>
      expect(toggle("Camera")).toHaveAttribute("aria-pressed", "true"),
    );
  });

  it("the defence switch carries its state on the button, not a child", async () => {
    get.mockResolvedValue(assessment({ require_code_defence: true }));
    renderBuilder();
    await screen.findByText("Backend Screen");

    expect(toggle("Ask them to explain their code")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    // A switch role nested inside a button announces an interactive control
    // inside an interactive control, with the same name twice.
    expect(document.querySelectorAll('[role="switch"]')).toHaveLength(0);
  });
});

describe("accessibility", () => {
  it("the permissions panel has no axe violations", async () => {
    renderBuilder();
    await screen.findByText("Backend Screen");

    const results = await axe.run(document.body, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa"] },
      // Contrast needs real layout, which jsdom does not provide; the
      // existing primitives suite makes the same exclusion for the same
      // reason.
      rules: { "color-contrast": { enabled: false } },
    });
    const violations = results.violations.map((v) => `${v.id}: ${v.nodes.length}`);
    expect(violations, violations.join(" | ")).toEqual([]);
  });
});

describe("who has been assigned, and whether anyone told them", () => {
  function assignment(over: Record<string, unknown> = {}) {
    return {
      id: "ag-1",
      assessment_id: "as-1",
      org_id: "org-1",
      candidate_username: "alice",
      status: "invited",
      invited_at: "2026-12-15T10:00:00+00:00",
      invite_status: "sent",
      ...over,
    };
  }

  it("says plainly when a candidate was never told", async () => {
    // The reason invite_status is persisted at all. Before this panel it was
    // written to the database and shown once, in an alert -- which is not an
    // employer being able to see it later.
    get.mockResolvedValue({ ...assessment(), status: "published" });
    assignments.mockResolvedValue([assignment({ invite_status: "no_account" })]);
    renderBuilder();

    expect(await screen.findByText(/No account yet/i)).toBeInTheDocument();
  });

  it("does not read a logged invite as a delivered one", async () => {
    // With no SMTP configured the mailer writes to a log and nobody receives
    // anything. Calling that "Emailed" is how someone waits a week for a
    // reply to a message that never left.
    get.mockResolvedValue({ ...assessment(), status: "published" });
    assignments.mockResolvedValue([assignment({ invite_status: "logged" })]);
    renderBuilder();

    expect(await screen.findByText(/no mail server configured/i)).toBeInTheDocument();
    expect(screen.queryByText("Emailed")).not.toBeInTheDocument();
  });

  it("offers a resend to whoever was not reached, and not to whoever was", async () => {
    get.mockResolvedValue({ ...assessment(), status: "published" });
    assignments.mockResolvedValue([
      assignment({ id: "ag-1", candidate_username: "reached", invite_status: "sent" }),
      assignment({ id: "ag-2", candidate_username: "missed", invite_status: "no_account" }),
    ]);
    renderBuilder();

    await screen.findByText("missed");
    expect(screen.getAllByRole("button", { name: /Resend/i })).toHaveLength(1);
  });

  it("updates the row in place when the resend lands", async () => {
    get.mockResolvedValue({ ...assessment(), status: "published" });
    assignments.mockResolvedValue([assignment({ invite_status: "no_account" })]);
    resendInvite.mockResolvedValue({ invite_status: "sent" });
    const user = userEvent.setup();
    renderBuilder();

    await user.click(await screen.findByRole("button", { name: /Resend/i }));

    await waitFor(() => expect(screen.getByText("Emailed")).toBeInTheDocument());
    expect(resendInvite).toHaveBeenCalledWith("as-1", "ag-1");
    expect(screen.queryByText(/No account yet/i)).not.toBeInTheDocument();
  });
});

describe("deleting a draft", () => {
  /** Open the dialog and press the Delete inside it, not the toolbar one. */
  async function confirmInDialog(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole("button", { name: /^Delete$/i }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: /^Delete$/i }));
  }

  it("asks in a real dialog rather than a native confirm", async () => {
    // window.confirm cannot be styled, is dismissed by whichever of Enter
    // and Escape the browser decides, and is the same box people click
    // through a dozen times a day. Asserting it is NOT used is the point of
    // the test: a regression here is silent and looks fine in a screenshot.
    const confirmed = vi.spyOn(window, "confirm");
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    await user.click(screen.getByRole("button", { name: /^Delete$/i }));

    expect(confirmed).not.toHaveBeenCalled();
    expect(await screen.findByRole("dialog")).toHaveAccessibleName(
      /Delete this assessment/i,
    );
    expect(remove).not.toHaveBeenCalled();
  });

  it("does nothing if the dialog is dismissed", async () => {
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    await user.click(screen.getByRole("button", { name: /^Delete$/i }));
    await user.click(await screen.findByRole("button", { name: /Keep it/i }));

    expect(remove).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("names the assessment, so it cannot be the wrong one", async () => {
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    await user.click(screen.getByRole("button", { name: /^Delete$/i }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Backend Screen")).toBeInTheDocument();
  });

  it("deletes and returns to the list once confirmed", async () => {
    remove.mockResolvedValue({ deleted: true });
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    await confirmInDialog(user);

    await waitFor(() => expect(remove).toHaveBeenCalledWith("as-1"));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/employer"));
  });

  it("shows the server's own refusal rather than inventing one", async () => {
    // The 409 explains that candidates are attached and points at archiving.
    // A generic "could not delete" would lose the only actionable part.
    const alerted = vi.spyOn(window, "alert").mockImplementation(() => {});
    remove.mockRejectedValue({
      response: { data: { detail: "…has been assigned to 2 candidate(s)… Archive it instead…" } },
    });
    const user = userEvent.setup();
    renderBuilder();
    await screen.findByText("Backend Screen");

    await confirmInDialog(user);

    await waitFor(() => expect(alerted).toHaveBeenCalled());
    expect(String(alerted.mock.calls[0][0])).toMatch(/Archive it instead/);
    expect(navigate).not.toHaveBeenCalled();
  });

  it("offers Archive instead of Delete once published", async () => {
    // Deleting a published assessment is refused by the server, so offering
    // the button is offering a dead end.
    get.mockResolvedValue({ ...assessment(), status: "published" });
    renderBuilder();
    await screen.findByText("Backend Screen");

    expect(screen.getByRole("button", { name: /Archive/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete/i })).not.toBeInTheDocument();
  });
});
