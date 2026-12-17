/**
 * AccountPage — the two rights that had no UI.
 * Location: frontend/src/pages/AccountPage.test.tsx
 *
 * Export and erasure have been on the server since the data-rights work and
 * were reachable only by curl. What is worth asserting is the part that is
 * easy to get wrong in the direction nobody notices: that erasure actually
 * ends the session, and that a failed erasure is never reported as a
 * success. The server returns 503 rather than 200 when it cannot reach the
 * object store, precisely so the person is not told their recordings are
 * gone while they are still in a bucket — a page that swallowed that would
 * undo the whole point of the status code.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const exportMyData = vi.fn();
const deleteMyAccount = vi.fn();
vi.mock("../api/platform", () => ({
  authApi: {
    exportMyData: (...a: unknown[]) => exportMyData(...a),
    deleteMyAccount: (...a: unknown[]) => deleteMyAccount(...a),
  },
}));

const logout = vi.fn();
let role = "candidate";
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "u1", username: "sam", role }, logout }),
}));

import AccountPage from "./AccountPage";
import { ThemeProvider } from "../theme/ThemeProvider";

function renderPage() {
  render(
    <ThemeProvider>
      <MemoryRouter>
        <AccountPage />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

/** Confirm through the typed dialog — the keyboard path, which is clickable. */
async function eraseViaDialog(user: ReturnType<typeof userEvent.setup>) {
  const trigger = screen.getByRole("button", { name: /Delete my account/i });
  trigger.focus();
  await user.keyboard("{Enter}");
  const dialog = await screen.findByRole("dialog");
  await user.type(screen.getByTestId("hold-confirm-word"), "delete");
  await user.click(within(dialog).getByRole("button", { name: /Delete my account/i }));
}

beforeEach(() => {
  role = "candidate";
  navigate.mockReset();
  logout.mockReset();
  exportMyData.mockReset();
  deleteMyAccount.mockReset();
});

describe("exporting", () => {
  it("downloads what the server returns as a JSON file", async () => {
    exportMyData.mockResolvedValue({ account: { username: "sam" } });
    const clicked = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /Download my data/i }));

    await waitFor(() => expect(clicked).toHaveBeenCalled());
    expect(exportMyData).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/downloaded as JSON/i)).toBeInTheDocument();
    clicked.mockRestore();
  });

  it("releases the object URL it made, rather than pinning the export in memory", async () => {
    exportMyData.mockResolvedValue({ account: {} });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const revoke = vi.spyOn(URL, "revokeObjectURL");
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /Download my data/i }));

    await waitFor(() => expect(revoke).toHaveBeenCalled());
  });

  it("says so when the export fails, instead of a silent no-op", async () => {
    exportMyData.mockRejectedValue(new Error("500"));
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /Download my data/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not be produced/i);
  });
});

describe("erasure", () => {
  it("ends the session and leaves, so no screen is left holding a dead token", async () => {
    deleteMyAccount.mockResolvedValue({ status: "deleted" });
    const user = userEvent.setup();
    renderPage();

    await eraseViaDialog(user);

    await waitFor(() => expect(deleteMyAccount).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(logout).toHaveBeenCalledTimes(1));
    // Carries a notice, because the page it lands on is the public home
    // page: without one, the most consequential action in the product ends
    // by silently swapping in a marketing page.
    expect(navigate).toHaveBeenCalledWith("/", {
      replace: true,
      state: { notice: expect.stringMatching(/deleted/i) },
    });
  });

  it("leaves before ending the session, so the redirect is not a race", async () => {
    // Clearing the user first re-renders this page inside a ProtectedRoute
    // that no longer admits it, and whichever of the two redirects lands
    // first decides where the person ends up. In the browser that showed up
    // as the sign-in page rather than home.
    deleteMyAccount.mockResolvedValue({ status: "deleted" });
    const order: string[] = [];
    navigate.mockImplementation(() => order.push("navigate"));
    logout.mockImplementation(() => {
      order.push("logout");
      return Promise.resolve();
    });
    const user = userEvent.setup();
    renderPage();

    await eraseViaDialog(user);

    await waitFor(() => expect(order).toEqual(["navigate", "logout"]));
  });

  it("does not log out when the server refused", async () => {
    // The 503 exists because the object store was unreachable and recordings
    // may still be there. Logging the person out anyway would leave them
    // with no way to see that it had not worked.
    deleteMyAccount.mockRejectedValue({
      response: { data: { detail: "Storage is unreachable; nothing was deleted." } },
    });
    const user = userEvent.setup();
    renderPage();

    await eraseViaDialog(user);

    expect(await screen.findByRole("alert")).toHaveTextContent(/Storage is unreachable/i);
    expect(logout).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("falls back to saying nothing was removed when the server says nothing", async () => {
    deleteMyAccount.mockRejectedValue(new Error("network"));
    const user = userEvent.setup();
    renderPage();

    await eraseViaDialog(user);

    expect(await screen.findByRole("alert")).toHaveTextContent(/Nothing has been removed/i);
  });
});

describe("an employer", () => {
  it("is not offered a delete the server is certain to refuse", async () => {
    role = "employer_admin";
    renderPage();

    expect(screen.queryByRole("button", { name: /Delete my account/i })).not.toBeInTheDocument();
    expect(screen.getByText(/cannot be self-deleted/i)).toBeInTheDocument();
    expect(screen.getByText(/Ask another admin/i)).toBeInTheDocument();
  });

  it("can still export, because that right is not conditional on the role", async () => {
    role = "employer_admin";
    renderPage();

    expect(screen.getByRole("button", { name: /Download my data/i })).toBeInTheDocument();
  });
});
