/**
 * AccountPage — export your data, or delete your account.
 * Location: frontend/src/pages/AccountPage.tsx
 *
 * The two data-rights endpoints have existed on the server since that work
 * landed, and nothing in the app called either of them. The privacy notice
 * printed the curl lines and left it at that, which makes a right conditional
 * on owning a terminal and knowing how to put a bearer token in a header.
 * That is not a right most people have.
 *
 * Erasure is the one action in this product that cannot be undone by anybody
 * -- no archive, no soft delete, no support request -- so it is the one
 * action behind a hold rather than a click.
 *
 * Employers cannot self-delete. The server refuses with a 409 explaining
 * that assessments and hiring decisions belong to the organisation rather
 * than to the person who happened to create them, so the button is not
 * offered to them at all and the same reason is given in its place. Showing
 * a control that is certain to be refused is a worse answer than the
 * sentence saying why.
 */

import { useCallback, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Download, ShieldAlert } from "lucide-react";

import { authApi } from "../api/platform";
import { useAuth } from "../auth/AuthContext";
import AppShell from "../ui/AppShell";
import HoldToConfirm from "../ui/HoldToConfirm";
import { Button, Card, SectionTitle } from "../ui";
import { EMPLOYER_NAV } from "./employer/nav";

/** What the server refuses an employer with, said before they try. */
const EMPLOYER_REFUSAL =
  "Employer accounts cannot be self-deleted. Assessments, assignments and " +
  "hiring decisions belong to the organisation rather than to you, and " +
  "removing your account would leave them with no owner. Ask another admin " +
  "in your organisation to remove you, or contact support to delete the " +
  "organisation itself.";

export default function AccountPage() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const isEmployer = user?.role === "employer_admin" || user?.role === "employer_member";

  const download = useCallback(async () => {
    setError(null);
    setNote(null);
    setExporting(true);
    try {
      const data = await authApi.exportMyData();
      // Built and revoked here rather than pointing an <a> at the endpoint:
      // the API needs a bearer token, which a plain navigation does not
      // carry, so linking straight to it would download a 401.
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `interview-assistant-${user?.username ?? "export"}.json`;
      link.click();
      URL.revokeObjectURL(url);
      setNote("Your data has been downloaded as JSON.");
    } catch {
      setError("That export could not be produced. Try again in a moment.");
    } finally {
      setExporting(false);
    }
  }, [user?.username]);

  const erase = useCallback(async () => {
    setError(null);
    setNote(null);
    try {
      await authApi.deleteMyAccount();
      // Leave first, then end the session. The other order races
      // ProtectedRoute: clearing the user re-renders this page inside a
      // guard that no longer admits it, and whichever of the two redirects
      // lands first decides where the person ends up.
      navigate("/", {
        replace: true,
        state: { notice: "Your account and everything recorded about you have been deleted." },
      });
      await logout();
    } catch (err: unknown) {
      // 503 here is the honest one: the object store was unreachable, so
      // recordings may still exist and the server refused to report a
      // successful erasure over them. Its own sentence says so.
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data
        ?.detail;
      setError(detail ?? "Your account could not be deleted. Nothing has been removed.");
    }
  }, [logout, navigate]);

  return (
    <AppShell title="Account and data" nav={isEmployer ? EMPLOYER_NAV : []}>
      <div className="mx-auto max-w-2xl space-y-6">
        <Card>
          <div className="px-5 py-4">
            <SectionTitle hint="Everything held about you, as JSON.">Export</SectionTitle>
            <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
              Your account record, your attempts, your scores and any proctoring events
              recorded about you. Audio, video and screen frames are analysed in memory and
              never stored, so they are not in here — what is kept is the scores derived
              from them.
            </p>
            <Button
              className="mt-4"
              variant="secondary"
              loading={exporting}
              onClick={() => void download()}
              leftIcon={<Download size={15} aria-hidden />}
            >
              Download my data
            </Button>
          </div>
        </Card>

        <Card>
          <div className="px-5 py-4">
            <SectionTitle hint="This cannot be undone by you, by us, or by support.">
              Delete your account
            </SectionTitle>

            {isEmployer ? (
              <p className="mt-2 flex gap-2.5 text-sm leading-relaxed text-[var(--text-secondary)]">
                <ShieldAlert
                  size={16}
                  className="mt-0.5 shrink-0 text-[var(--text-muted)]"
                  aria-hidden
                />
                <span>{EMPLOYER_REFUSAL}</span>
              </p>
            ) : (
              <>
                <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
                  Your account, your practice history, your attempts and their scores, and
                  any recordings or files you uploaded are all removed. Assessments an
                  employer assigned to you stop showing you as a candidate. There is no
                  archive and no recovery window.
                </p>
                <HoldToConfirm
                  className="mt-4"
                  confirmWord="delete"
                  busyLabel="Deleting…"
                  description={
                    <>
                      This deletes the account <b>{user?.username}</b> and everything
                      recorded about you. It cannot be undone.
                    </>
                  }
                  onConfirm={erase}
                >
                  Delete my account
                </HoldToConfirm>
              </>
            )}
          </div>
        </Card>

        {note && (
          <p role="status" className="text-sm text-[var(--success)]">
            {note}
          </p>
        )}
        {error && (
          <p role="alert" className="text-sm text-[var(--error)]">
            {error}
          </p>
        )}
      </div>
    </AppShell>
  );
}
