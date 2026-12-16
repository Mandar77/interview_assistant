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
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";

const { get, update } = vi.hoisted(() => ({ get: vi.fn(), update: vi.fn() }));

vi.mock("../../api/platform", () => ({
  assessmentApi: {
    get,
    update,
    assign: vi.fn(),
    generateFromJd: vi.fn(),
    saveAsTemplate: vi.fn(),
    addFromBank: vi.fn(),
  },
  cultureApi: { summary: vi.fn().mockResolvedValue({}) },
}));

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useParams: () => ({ id: "as-1" }), useNavigate: () => vi.fn() };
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
