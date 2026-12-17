/**
 * AuthPage: the sign-in form.
 * Location: frontend/src/pages/AuthPage.signin.test.tsx
 *
 * There were no tests for signing in. The invite flow has its own file and
 * the browser suite signs up but never signs back in, so the most-used form
 * in the product was the least covered one — and it had been rendering two
 * boxes for the same value, with the same placeholder, under different
 * labels, with the first of them `type="email"` so it rejected the username
 * the second one invited.
 *
 * Nothing about that is visible to a type checker or a linter. It is only
 * visible to someone looking at the form, or to a test that counts fields.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useNavigate: () => navigate,
    useSearchParams: () => [new URLSearchParams(""), vi.fn()],
  };
});

vi.mock("../api/platform", () => ({
  authApi: { previewInvite: vi.fn() },
}));

const login = vi.fn();
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ login, signup: vi.fn(), join: vi.fn() }),
}));

import AuthPage from "./AuthPage";
import { ThemeProvider } from "../theme/ThemeProvider";

function renderSignIn() {
  render(
    <ThemeProvider>
      <MemoryRouter>
        <AuthPage initialMode="login" />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  login.mockReset();
  navigate.mockReset();
});

describe("the sign-in form", () => {
  it("asks for one identifier and one password, not two identifiers", () => {
    renderSignIn();

    const boxes = screen.getAllByRole("textbox");
    expect(boxes).toHaveLength(1);
    expect(screen.getByLabelText(/Email or username/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/^Email$/i)).not.toBeInTheDocument();
  });

  it("accepts a username, which the duplicate email field would have rejected", async () => {
    // type="email" fails HTML5 validation on a bare username, so the field
    // that was labelled "Email or username" was the only one of the two that
    // could take what it asked for.
    const user = userEvent.setup();
    login.mockResolvedValue({ role: "candidate" });
    renderSignIn();

    const identifier = screen.getByLabelText(/Email or username/i);
    expect(identifier).toHaveAttribute("type", "text");

    await user.type(identifier, "janedoe");
    await user.type(screen.getByLabelText(/^Password$/i), "correct-horse-battery-staple");
    await user.click(screen.getByRole("button", { name: /Sign in/i }));

    expect(login).toHaveBeenCalledWith("janedoe", "correct-horse-battery-staple");
  });

  it("says it takes either, so nobody has to guess", () => {
    renderSignIn();
    expect(screen.getByPlaceholderText(/you@company.com or janedoe/i)).toBeInTheDocument();
  });
});

describe("the sign-up form", () => {
  it("still asks for an email and a username separately", async () => {
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <MemoryRouter>
          <AuthPage initialMode="signup" />
        </MemoryRouter>
      </ThemeProvider>,
    );
    await user.click(screen.getByRole("button", { name: /^Candidate$/ }));

    expect(screen.getByLabelText(/^Email$/i)).toHaveAttribute("type", "email");
    expect(screen.getByLabelText(/^Username$/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Password$/i)).toBeInTheDocument();
  });
});
