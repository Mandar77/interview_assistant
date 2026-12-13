/**
 * AuthPage: joining an organisation from an invite link.
 * Location: frontend/src/pages/AuthPage.invite.test.tsx
 *
 * The invite decides the org AND the role, so the account-type switch and the
 * organisation field are not merely unnecessary while joining — leaving them
 * on screen would invite somebody to make a choice the server is going to
 * ignore, which is worse than not offering it.
 *
 * The banner is shown before the form on purpose: somebody who was forwarded
 * a link that is not for them should learn that here, not after filling in a
 * password.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AuthPage from "./AuthPage";
import { ThemeProvider } from "../theme/ThemeProvider";

const navigate = vi.fn();
let search = "";
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    useNavigate: () => navigate,
    useSearchParams: () => [new URLSearchParams(search), vi.fn()],
  };
});

const previewInvite = vi.fn();
vi.mock("../api/platform", () => ({
  authApi: { previewInvite: (...a: unknown[]) => previewInvite(...a) },
}));

const signup = vi.fn();
const login = vi.fn();
const join = vi.fn();
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ login, signup, join }),
}));

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <AuthPage />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  search = "";
  previewInvite.mockResolvedValue({
    state: "pending",
    org_name: "Acme Inc.",
    email: "bob@example.com",
    role: "employer_member",
    expires_at: "2026-02-08T00:00:00Z",
  });
  signup.mockResolvedValue({ role: "employer_admin" });
  join.mockResolvedValue({ role: "employer_member" });
});

describe("arriving with an invite link", () => {
  beforeEach(() => {
    search = "?invite=tok-123";
  });

  it("says what is being joined, and as what", async () => {
    renderPage();
    const banner = await screen.findByTestId("invite-banner");
    expect(banner).toHaveTextContent(/joining acme inc\. as a reviewer/i);
  });

  it("names the address the invite is for", async () => {
    renderPage();
    // So a forwarded link is spotted before a password is typed, not after.
    expect(await screen.findByTestId("invite-banner")).toHaveTextContent(
      /this invite is for bob@example\.com/i,
    );
  });

  it("prefills that address, because it is the only one that works", async () => {
    renderPage();
    await screen.findByTestId("invite-banner");
    expect(screen.getByPlaceholderText("you@company.com")).toHaveValue("bob@example.com");
  });

  it("hides the account-type switch, which the invite has already decided", async () => {
    renderPage();
    await screen.findByTestId("invite-banner");
    expect(screen.queryByRole("button", { name: "Candidate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Employer" })).not.toBeInTheDocument();
  });

  it("hides the organisation field, which would create a second org", async () => {
    renderPage();
    await screen.findByTestId("invite-banner");
    expect(screen.queryByPlaceholderText("Acme Inc.")).not.toBeInTheDocument();
  });

  it("joins rather than signs up, which is a different endpoint", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("invite-banner");

    await user.type(screen.getByPlaceholderText("janedoe"), "bob");
    await user.type(screen.getByPlaceholderText(/at least 8 characters/i), "a-long-enough-passphrase");
    await user.click(screen.getByRole("button", { name: /create account/i }));

    await waitFor(() => expect(join).toHaveBeenCalled());
    expect(join.mock.calls[0][0]).toMatchObject({
      email: "bob@example.com",
      username: "bob",
      invite_token: "tok-123",
    });
    // /signup creates an organisation and is limited to five per fifteen
    // minutes. Routing a colleague through it is what made onboarding a
    // team take an afternoon.
    expect(signup).not.toHaveBeenCalled();
    // No role and no organisation name: the invite decides both.
    expect(join.mock.calls[0][0]).not.toHaveProperty("role");
    expect(join.mock.calls[0][0]).not.toHaveProperty("organization_name");
  });

  it("hides the organisation field even if Employer was clicked first", async () => {
    // The preview is async. Somebody quick can pick Employer BEFORE it
    // resolves and the switch disappears -- which leaves `role` set to
    // employer_admin with the org field showing, asking for a name that
    // would create a second organisation the server is going to ignore.
    let resolve!: (v: unknown) => void;
    previewInvite.mockReturnValue(new Promise((r) => { resolve = r; }));

    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Employer" }));
    expect(screen.getByPlaceholderText("Acme Inc.")).toBeInTheDocument();

    resolve({
      state: "pending",
      org_name: "Acme Inc.",
      email: "bob@example.com",
      role: "employer_member",
    });

    await screen.findByTestId("invite-banner");
    expect(screen.queryByPlaceholderText("Acme Inc.")).not.toBeInTheDocument();
  });

  it("switches to signup without being asked", async () => {
    renderPage();
    await screen.findByTestId("invite-banner");
    expect(screen.getByRole("button", { name: /create account/i })).toBeInTheDocument();
  });
});

describe("a link that will not work", () => {
  it.each([
    ["accepted", /already been used/i],
    ["revoked", /was cancelled/i],
    ["expired", /has expired/i],
    ["unknown", /not valid/i],
  ])("explains a %s invite rather than failing at submit", async (state, message) => {
    search = "?invite=tok-123";
    previewInvite.mockResolvedValue({
      state,
      detail: {
        accepted: "That invite has already been used. Ask for a new one.",
        revoked: "That invite was cancelled. Ask for a new one.",
        expired: "That invite has expired. Ask for a new one.",
        unknown: "That invite link is not valid.",
      }[state as string],
    });
    renderPage();
    expect(await screen.findByTestId("invite-banner")).toHaveTextContent(message);
  });

  it("does not send a token the preview already refused", async () => {
    search = "?invite=tok-123";
    previewInvite.mockResolvedValue({ state: "expired", detail: "That invite has expired." });
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("invite-banner");

    await user.type(screen.getByPlaceholderText("you@company.com"), "bob@example.com");
    await user.type(screen.getByPlaceholderText("janedoe"), "bob");
    await user.type(screen.getByPlaceholderText(/at least 8 characters/i), "a-long-enough-passphrase");
    await user.click(screen.getByRole("button", { name: /create account/i }));

    // A link the preview already refused falls back to ordinary signup
    // rather than sending a token the server will reject anyway.
    await waitFor(() => expect(signup).toHaveBeenCalled());
    expect(signup.mock.calls[0][0]).not.toHaveProperty("invite_token");
    expect(join).not.toHaveBeenCalled();
  });

  it("survives a preview that never answers", async () => {
    search = "?invite=tok-123";
    previewInvite.mockRejectedValue(new Error("offline"));
    renderPage();
    expect(await screen.findByTestId("invite-banner")).toHaveTextContent(/not valid/i);
  });
});

describe("the ordinary signup, with no invite", () => {
  it("asks nothing about invites", async () => {
    renderPage();
    await screen.findByRole("button", { name: /sign in/i });
    expect(previewInvite).not.toHaveBeenCalled();
    expect(screen.queryByTestId("invite-banner")).not.toBeInTheDocument();
    expect(join).not.toHaveBeenCalled();
  });
});
