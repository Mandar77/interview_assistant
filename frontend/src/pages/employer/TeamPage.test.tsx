/**
 * TeamPage behaviour tests.
 * Location: frontend/src/pages/employer/TeamPage.test.tsx
 *
 * The claim worth defending hardest is the one-time link. Only the token's
 * digest is stored, so there is genuinely no way to show it again — and a
 * screen that let somebody close the dialog and go looking for it later would
 * be making a promise the backend cannot keep.
 *
 * The rest is about who may do what: a reviewer can see who else is in the
 * org, because knowing who can read a candidate's submission is not a
 * privileged fact, but cannot hand out memberships — otherwise anybody you
 * invite to review can invite anybody else.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import TeamPage from "./TeamPage";
import { ThemeProvider } from "../../theme/ThemeProvider";

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const members = vi.fn();
const invites = vi.fn();
const createInvite = vi.fn();
const revokeInvite = vi.fn();
vi.mock("../../api/platform", () => ({
  authApi: {
    members: (...a: unknown[]) => members(...a),
    invites: (...a: unknown[]) => invites(...a),
    createInvite: (...a: unknown[]) => createInvite(...a),
    revokeInvite: (...a: unknown[]) => revokeInvite(...a),
  },
}));

let role = "employer_admin";
vi.mock("../../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "e1", username: "ann", role }, logout: vi.fn() }),
}));

function member(over: Record<string, unknown> = {}) {
  return { id: "e1", username: "ann", full_name: "Ann", role: "employer_admin", is_you: true, ...over };
}

function invite(over: Record<string, unknown> = {}) {
  return {
    id: "i1",
    email: "bob@example.com",
    role: "employer_member",
    invited_by_username: "ann",
    created_at: "2026-02-01T00:00:00Z",
    expires_at: "2026-02-08T00:00:00Z",
    accepted_at: null,
    revoked_at: null,
    state: "pending",
    ...over,
  };
}

function renderPage() {
  return render(
    <ThemeProvider>
      <MemoryRouter>
        <TeamPage />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  role = "employer_admin";
  members.mockResolvedValue([member(), member({ id: "e2", username: "bob", full_name: "Bob", role: "employer_member", is_you: false })]);
  invites.mockResolvedValue([invite()]);
  createInvite.mockResolvedValue({ invite: invite({ email: "cat@example.com" }), token: "tok-123" });
  revokeInvite.mockResolvedValue({ revoked: "i1" });
});

describe("the member list", () => {
  it("shows everyone, marks you, and names the roles", async () => {
    renderPage();
    const list = within(await screen.findByTestId("members"));
    expect(list.getByText("Ann")).toBeInTheDocument();
    expect(list.getByText("Bob")).toBeInTheDocument();
    expect(list.getByText("you")).toBeInTheDocument();
    expect(list.getByText("Admin")).toBeInTheDocument();
    expect(list.getByText("Reviewer")).toBeInTheDocument();
  });

  it("says plainly when you are alone, and why that matters", async () => {
    members.mockResolvedValue([member()]);
    renderPage();
    // The features that need a second person are the reason this page exists.
    expect(await screen.findByText(/you are the only person here/i)).toBeInTheDocument();
    expect(screen.getByText(/nothing to withhold/i)).toBeInTheDocument();
  });

  it("drops that note once somebody else is here", async () => {
    renderPage();
    await screen.findByTestId("members");
    expect(screen.queryByText(/you are the only person here/i)).not.toBeInTheDocument();
  });
});

describe("creating an invite", () => {
  it("sends the address and role, then shows the link once", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("members");

    await user.type(screen.getByLabelText(/email address/i), "cat@example.com");
    await user.selectOptions(screen.getByLabelText("Role"), "employer_admin");
    await user.click(screen.getByRole("button", { name: /create invite/i }));

    await waitFor(() =>
      expect(createInvite).toHaveBeenCalledWith("cat@example.com", "employer_admin"),
    );
    const panel = within(await screen.findByTestId("fresh-invite"));
    expect(panel.getByText(/send this link to cat@example.com/i)).toBeInTheDocument();
    // The honest part: the backend stores only a digest, so there is no
    // second chance and the screen has to say so at the moment it appears.
    expect(panel.getByText(/only time it will be shown/i)).toBeInTheDocument();
    expect(panel.getByText(/signup\?invite=tok-123/)).toBeInTheDocument();
  });

  it("shows no link until one has been made", async () => {
    renderPage();
    await screen.findByTestId("members");
    expect(screen.queryByTestId("fresh-invite")).not.toBeInTheDocument();
  });

  it("reloads the list so a new invite is server-confirmed, not assumed", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("members");
    await user.type(screen.getByLabelText(/email address/i), "cat@example.com");
    await user.click(screen.getByRole("button", { name: /create invite/i }));
    await waitFor(() => expect(invites).toHaveBeenCalledTimes(2));
  });

  it("reports a refusal instead of pretending it worked", async () => {
    const user = userEvent.setup();
    createInvite.mockRejectedValue({
      response: { data: { detail: "Someone already has an account with that email address." } },
    });
    renderPage();
    await screen.findByTestId("members");
    await user.type(screen.getByLabelText(/email address/i), "taken@example.com");
    await user.click(screen.getByRole("button", { name: /create invite/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/already has an account/i);
    expect(screen.queryByTestId("fresh-invite")).not.toBeInTheDocument();
  });

  it("will not send an empty address", async () => {
    renderPage();
    await screen.findByTestId("members");
    expect(screen.getByRole("button", { name: /create invite/i })).toBeDisabled();
  });
});

describe("the invite list", () => {
  it("offers to cancel a pending invite", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: /cancel the invite to bob/i }));
    await waitFor(() => expect(revokeInvite).toHaveBeenCalledWith("i1"));
  });

  it("does not offer to cancel one that is already spent", async () => {
    invites.mockResolvedValue([invite({ state: "accepted", accepted_at: "2026-02-02T00:00:00Z" })]);
    renderPage();
    await screen.findByTestId("invites");
    // Cancelling would not remove the account it created, and saying
    // "revoked" would imply it had.
    expect(
      screen.queryByRole("button", { name: /cancel the invite/i }),
    ).not.toBeInTheDocument();
  });

  it("says which state each invite is in", async () => {
    invites.mockResolvedValue([
      invite({ id: "a", email: "a@example.com", state: "pending" }),
      invite({ id: "b", email: "b@example.com", state: "expired" }),
    ]);
    renderPage();
    const list = within(await screen.findByTestId("invites"));
    expect(list.getByText("pending")).toBeInTheDocument();
    expect(list.getByText("expired")).toBeInTheDocument();
  });
});

describe("a reviewer, not an admin", () => {
  beforeEach(() => {
    role = "employer_member";
  });

  it("can see who else is in the org", async () => {
    renderPage();
    const list = within(await screen.findByTestId("members"));
    expect(list.getByText("Bob")).toBeInTheDocument();
  });

  it("is not offered the invite form", async () => {
    renderPage();
    await screen.findByTestId("members");
    // Otherwise anybody you invite to review can invite anybody else.
    expect(screen.queryByRole("button", { name: /create invite/i })).not.toBeInTheDocument();
  });

  it("does not even ask for the invite list", async () => {
    renderPage();
    await screen.findByTestId("members");
    expect(invites).not.toHaveBeenCalled();
  });
});
