/**
 * EmployerDashboard behaviour tests.
 * Location: frontend/src/pages/employer/EmployerDashboard.test.tsx
 *
 * This page creates records, so the cases worth holding are the ones that
 * stop it creating the wrong ones: an assessment with a blank or untrimmed
 * title, or a second one from a stray Enter. The listing maths matters less
 * but is still the only place a recruiter sees how big an assessment is
 * before opening it, and it sums across sections, which is easy to get wrong.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import EmployerDashboard from "./EmployerDashboard";
import { ThemeProvider } from "../../theme/ThemeProvider";

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const list = vi.fn();
const create = vi.fn();
const templates = vi.fn();
const fromTemplate = vi.fn();
vi.mock("../../api/platform", () => ({
  assessmentApi: {
    list: (...a: unknown[]) => list(...a),
    create: (...a: unknown[]) => create(...a),
    templates: (...a: unknown[]) => templates(...a),
    fromTemplate: (...a: unknown[]) => fromTemplate(...a),
  },
}));

function template(over: Record<string, unknown> = {}) {
  return {
    id: "starter:ai-assisted-coding",
    org_id: "o1",
    name: "AI-assisted coding screen",
    description: "The candidate may use the in-IDE assistant, including agent mode.",
    sections: [{ id: "s1", title: "Coding", questions: [{ id: "q1" }] }],
    permissions: { allow_ai_assistant: true },
    built_in: true,
    created_at: "1970-01-01T00:00:00Z",
    ...over,
  };
}

vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "e1", username: "recruiter", role: "employer_admin" }, logout: vi.fn() }),
}));

function assessment(overrides: Record<string, unknown> = {}) {
  return {
    id: "a1",
    title: "SDE Intern",
    status: "draft",
    sections: [
      { id: "s1", title: "Coding", questions: [{ id: "q1" }, { id: "q2" }] },
      { id: "s2", title: "Behavioural", questions: [{ id: "q3" }] },
    ],
    ...overrides,
  };
}

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <EmployerDashboard />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

const titleField = () => screen.getByPlaceholderText(/Name a new assessment/i);
const createButton = () => screen.getByRole("button", { name: /^Create$/ });

beforeEach(() => {
  vi.clearAllMocks();
  list.mockResolvedValue([]);
  create.mockResolvedValue({ id: "new-1", title: "SDE Intern" });
  templates.mockResolvedValue([]);
  fromTemplate.mockResolvedValue({ id: "from-tmpl-1" });
});

describe("starting from a template", () => {
  // The template API existed and was rendered nowhere, so even an org's own
  // saved presets were unreachable -- and the AI-assisted format, which is
  // the thing this product does that others do not, was discoverable only
  // by an author who already knew to assemble it by hand.
  it("shows the built-in starters", async () => {
    templates.mockResolvedValue([template(), template({
      id: "starter:classic-coding", name: "Classic coding screen",
      permissions: { allow_ai_assistant: false },
    })]);
    renderPage();

    expect(await screen.findByText("AI-assisted coding screen")).toBeInTheDocument();
    expect(screen.getByText("Classic coding screen")).toBeInTheDocument();
  });

  it("marks the one that allows an assistant", async () => {
    templates.mockResolvedValue([template(), template({
      id: "starter:classic-coding", name: "Classic coding screen",
      permissions: { allow_ai_assistant: false },
    })]);
    renderPage();

    const card = await screen.findByRole("button", { name: /AI-assisted coding screen/ });
    expect(within(card).getByText("AI allowed")).toBeInTheDocument();
    const classic = screen.getByRole("button", { name: /Classic coding screen/ });
    expect(within(classic).queryByText("AI allowed")).not.toBeInTheDocument();
  });

  it("says which are built in and which the org saved", async () => {
    templates.mockResolvedValue([
      template(),
      template({ id: "uuid-1", name: "Our standard screen", built_in: false }),
    ]);
    renderPage();

    const builtIn = await screen.findByRole("button", { name: /AI-assisted coding screen/ });
    expect(within(builtIn).getByText(/built in/)).toBeInTheDocument();
    const own = screen.getByRole("button", { name: /Our standard screen/ });
    expect(within(own).getByText(/yours/)).toBeInTheDocument();
  });

  it("creates from the template and opens it", async () => {
    const user = userEvent.setup();
    templates.mockResolvedValue([template()]);
    renderPage();

    await user.click(await screen.findByRole("button", { name: /AI-assisted coding screen/ }));
    await waitFor(() => expect(fromTemplate).toHaveBeenCalledWith("starter:ai-assisted-coding"));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/employer/assessments/from-tmpl-1"));
  });

  it("shows no section at all when there are no templates", async () => {
    templates.mockResolvedValue([]);
    renderPage();
    await screen.findByText("No assessments yet");
    expect(screen.queryByText(/Start from a template/i)).not.toBeInTheDocument();
  });

  it("keeps the page working when the template fetch fails", async () => {
    // A failed fetch costs the shortcut, not the page.
    templates.mockRejectedValue(new Error("offline"));
    renderPage();
    expect(await screen.findByText("No assessments yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Create$/ })).toBeInTheDocument();
  });
});

describe("the assessment list", () => {
  it("invites a first assessment when there are none", async () => {
    renderPage();
    expect(await screen.findByText("No assessments yet")).toBeInTheDocument();
  });

  it("sums the questions across every section", async () => {
    list.mockResolvedValue([assessment()]);
    renderPage();

    const row = await screen.findByRole("button", { name: /SDE Intern/ });
    // 2 sections, 2 + 1 questions. Counting only the first section is the
    // easy mistake, and it understates every multi-section assessment.
    expect(within(row).getByText(/2 sections · 3 questions/)).toBeInTheDocument();
  });

  it("says section and question in the singular when there is one of each", async () => {
    list.mockResolvedValue([
      assessment({ sections: [{ id: "s1", title: "Coding", questions: [{ id: "q1" }] }] }),
    ]);
    renderPage();

    const row = await screen.findByRole("button", { name: /SDE Intern/ });
    expect(within(row).getByText(/1 section · 1 question$/)).toBeInTheDocument();
  });

  it("counts an assessment with no questions as zero, not blank", async () => {
    list.mockResolvedValue([assessment({ sections: [] })]);
    renderPage();

    const row = await screen.findByRole("button", { name: /SDE Intern/ });
    expect(within(row).getByText(/0 sections · 0 questions/)).toBeInTheDocument();
  });

  it("shows the publication status", async () => {
    list.mockResolvedValue([assessment({ status: "published" })]);
    renderPage();
    expect(await screen.findByText("published")).toBeInTheDocument();
  });

  it("opens an assessment when its row is chosen", async () => {
    const user = userEvent.setup();
    list.mockResolvedValue([assessment()]);
    renderPage();

    await user.click(await screen.findByRole("button", { name: /SDE Intern/ }));
    expect(navigate).toHaveBeenCalledWith("/employer/assessments/a1");
  });
});

describe("creating an assessment", () => {
  it("refuses an empty title", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No assessments yet");

    await user.click(createButton());
    // An untitled assessment is a record someone has to find and delete.
    expect(create).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("refuses a title that is only whitespace", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No assessments yet");

    await user.type(titleField(), "   ");
    await user.click(createButton());
    expect(create).not.toHaveBeenCalled();
  });

  it("trims the title before sending it", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No assessments yet");

    await user.type(titleField(), "  Backend Screen  ");
    await user.click(createButton());

    await waitFor(() => expect(create).toHaveBeenCalledWith({ title: "Backend Screen" }));
  });

  it("opens the new assessment straight away", async () => {
    const user = userEvent.setup();
    create.mockResolvedValue({ id: "new-1" });
    renderPage();
    await screen.findByText("No assessments yet");

    await user.type(titleField(), "Backend Screen");
    await user.click(createButton());

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/employer/assessments/new-1"));
  });

  it("accepts Enter in the title field", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No assessments yet");

    await user.type(titleField(), "Backend Screen{Enter}");
    await waitFor(() => expect(create).toHaveBeenCalledWith({ title: "Backend Screen" }));
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("clears the field so Enter twice cannot create a duplicate", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No assessments yet");

    await user.type(titleField(), "Backend Screen{Enter}");
    await waitFor(() => expect(titleField()).toHaveValue(""));

    await user.type(titleField(), "{Enter}");
    expect(create).toHaveBeenCalledTimes(1);
  });
});
