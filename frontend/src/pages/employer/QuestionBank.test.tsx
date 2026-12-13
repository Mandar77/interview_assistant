/**
 * QuestionBank behaviour tests.
 * Location: frontend/src/pages/employer/QuestionBank.test.tsx
 *
 * Three things this screen has to get right, and they are all about not
 * misleading the author doing the picking:
 *
 *   * the tag list is drawn from the WHOLE bank, so it can widen a search
 *     that has gone too narrow. A filter UI that only ever offers what you
 *     already found is a dead end dressed as a control;
 *   * tags are ANDed, and the screen says so — "any of these" is the reading
 *     people assume and it is the opposite of what happens;
 *   * a question nobody rated reads as unrated, not as "medium".
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import QuestionBank from "./QuestionBank";
import { ThemeProvider } from "../../theme/ThemeProvider";

const bank = vi.fn();
const addFromBank = vi.fn();
const deleteFromBank = vi.fn();
vi.mock("../../api/platform", () => ({
  assessmentApi: {
    bank: (...a: unknown[]) => bank(...a),
    addFromBank: (...a: unknown[]) => addFromBank(...a),
    deleteFromBank: (...a: unknown[]) => deleteFromBank(...a),
  },
}));

function question(over: Record<string, unknown> = {}) {
  return {
    id: "q1",
    org_id: "o1",
    title: "Two sum",
    difficulty: "easy",
    tags: ["arrays", "python"],
    type: "coding",
    prompt: "Return the indices of the two numbers that add to the target.",
    expected_duration_mins: 20,
    scoring_mode: "manual",
    max_score: 10,
    skill_tags: [],
    evaluation_criteria: [],
    created_at: "1970-01-01T00:00:00Z",
    built_in: true,
    ...over,
  };
}

function listing(over: Record<string, unknown> = {}) {
  return {
    questions: [question()],
    tags: [
      { tag: "python", count: 3 },
      { tag: "arrays", count: 2 },
      { tag: "graphs", count: 1 },
    ],
    total: 5,
    ...over,
  };
}

const onAdded = vi.fn();
const onClose = vi.fn();

function renderBank(props: Record<string, unknown> = {}) {
  return render(
    <ThemeProvider>
      <QuestionBank
        open
        onClose={onClose}
        assessmentId="a1"
        onAdded={onAdded}
        {...props}
      />
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  bank.mockResolvedValue(listing());
  addFromBank.mockResolvedValue({ id: "a1", sections: [] });
  deleteFromBank.mockResolvedValue({ deleted: "q1" });
});

describe("browsing the bank", () => {
  it("lists what is in it", async () => {
    renderBank();
    expect(await screen.findByText("Two sum")).toBeInTheDocument();
    expect(screen.getByText(/return the indices/i)).toBeInTheDocument();
  });

  it("asks for nothing when no filter is set", async () => {
    renderBank();
    await waitFor(() => expect(bank).toHaveBeenCalledWith({}));
  });

  it("says a question nobody rated is unrated, not medium", async () => {
    bank.mockResolvedValue(listing({ questions: [question({ difficulty: null })] }));
    renderBank();
    expect(await screen.findByText("unrated")).toBeInTheDocument();
    expect(screen.queryByText("medium")).not.toBeInTheDocument();
  });

  it("marks a built-in, because it cannot be deleted", async () => {
    renderBank();
    await screen.findByText("Two sum");
    expect(screen.getByText("built-in")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /remove two sum/i }),
    ).not.toBeInTheDocument();
  });

  it("offers to remove one of your own", async () => {
    const user = userEvent.setup();
    bank.mockResolvedValue(
      listing({ questions: [question({ built_in: false, title: "Mine" })] }),
    );
    renderBank();
    await user.click(await screen.findByRole("button", { name: /remove mine/i }));
    await waitFor(() => expect(deleteFromBank).toHaveBeenCalledWith("q1"));
    // Reloaded, so the list reflects the deletion rather than keeping a row
    // that is no longer there.
    expect(bank).toHaveBeenCalledTimes(2);
  });

  it("says adding takes a copy", async () => {
    renderBank();
    await screen.findByText("Two sum");
    expect(
      screen.getByText(/will not change an assessment you already built from it/i),
    ).toBeInTheDocument();
  });
});

describe("filtering", () => {
  it("sends the search to the API", async () => {
    const user = userEvent.setup();
    renderBank();
    await screen.findByText("Two sum");
    await user.type(screen.getByLabelText(/search the bank/i), "graph");
    await waitFor(() => expect(bank).toHaveBeenLastCalledWith({ q: "graph" }));
  });

  it("sends the difficulty to the API", async () => {
    const user = userEvent.setup();
    renderBank();
    await screen.findByText("Two sum");
    await user.selectOptions(screen.getByLabelText("Difficulty"), "hard");
    await waitFor(() => expect(bank).toHaveBeenLastCalledWith({ difficulty: "hard" }));
  });

  it("ANDs tags, and says so", async () => {
    const user = userEvent.setup();
    renderBank();
    const tags = within(await screen.findByTestId("bank-tags"));
    await user.click(tags.getByRole("button", { name: /python/ }));
    await user.click(tags.getByRole("button", { name: /arrays/ }));

    await waitFor(() => expect(bank).toHaveBeenLastCalledWith({ tags: "python,arrays" }));
    // "any of these" is the reading people assume, and it is the opposite.
    expect(screen.getByText(/tagged with all of: python, arrays/i)).toBeInTheDocument();
  });

  it("lets a picked tag be unpicked", async () => {
    const user = userEvent.setup();
    renderBank();
    const tags = within(await screen.findByTestId("bank-tags"));
    const python = tags.getByRole("button", { name: /python/ });
    await user.click(python);
    expect(python).toHaveAttribute("aria-pressed", "true");
    await user.click(python);
    expect(python).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(bank).toHaveBeenLastCalledWith({}));
  });

  it("keeps the whole bank's tags on screen while filtered", async () => {
    const user = userEvent.setup();
    renderBank();
    const tags = within(await screen.findByTestId("bank-tags"));
    await user.click(tags.getByRole("button", { name: /python/ }));
    await waitFor(() => expect(bank).toHaveBeenLastCalledWith({ tags: "python" }));

    // "graphs" matches nothing under the current filter, and it has to stay
    // clickable — otherwise this control can only ever narrow.
    expect(
      within(screen.getByTestId("bank-tags")).getByRole("button", { name: /graphs/ }),
    ).toBeInTheDocument();
  });

  it("says an empty result is the filter's doing, not an empty bank", async () => {
    bank.mockResolvedValue(listing({ questions: [], total: 5 }));
    renderBank();
    expect(await screen.findByText(/no question in the bank matches those filters/i))
      .toBeInTheDocument();
  });

  it("says an empty bank is an empty bank", async () => {
    bank.mockResolvedValue(listing({ questions: [], tags: [], total: 0 }));
    renderBank();
    expect(await screen.findByText(/the bank is empty/i)).toBeInTheDocument();
  });
});

describe("adding to an assessment", () => {
  it("adds into a new section when none was named", async () => {
    const user = userEvent.setup();
    renderBank();
    await user.click(await screen.findByRole("button", { name: /^add$/i }));
    await waitFor(() => expect(addFromBank).toHaveBeenCalledWith("a1", "q1", undefined));
    expect(onAdded).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("adds into the section it was opened from", async () => {
    const user = userEvent.setup();
    renderBank({ sectionId: "s1" });
    await user.click(await screen.findByRole("button", { name: /^add$/i }));
    await waitFor(() => expect(addFromBank).toHaveBeenCalledWith("a1", "q1", "s1"));
  });

  it("reports a failure instead of closing on it", async () => {
    const user = userEvent.setup();
    addFromBank.mockRejectedValue(new Error("nope"));
    renderBank();
    await user.click(await screen.findByRole("button", { name: /^add$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not add that question/i);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("reports a failure to load rather than showing an empty bank", async () => {
    bank.mockRejectedValue(new Error("offline"));
    renderBank();
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load the question bank/i);
  });
});
