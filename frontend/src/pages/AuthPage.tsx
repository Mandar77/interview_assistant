/**
 * AuthPage — login + signup (candidate / employer).
 * Location: frontend/src/pages/AuthPage.tsx
 *
 * Split layout: a focused form panel on a quiet canvas with a subtle grid
 * backdrop and a brand/feature rail on wider screens. Fully themed.
 */

import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ArrowRight, Briefcase, User, UserCheck } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import { authApi, type UserRole } from "../api/platform";
import { Button, Input, Label } from "../ui";
import { BrandMark } from "../ui/AppShell";
import ThemeToggle from "../theme/ThemeToggle";

type Mode = "login" | "signup";

export default function AuthPage({ initialMode = "login" }: { initialMode?: Mode }) {
  const navigate = useNavigate();
  const { login, signup, join } = useAuth();

  const [mode, setMode] = useState<Mode>(initialMode);
  const [role, setRole] = useState<UserRole>("candidate");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [orgName, setOrgName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  /* ── Joining somebody's organisation ──
     The link carries a token. It decides the org AND the role, so when one
     is present the account-type switch and the organisation field are both
     beside the point and are hidden rather than left there to mislead. */
  const [params] = useSearchParams();
  const inviteToken = params.get("invite") || "";
  const [invite, setInvite] = useState<Awaited<
    ReturnType<typeof authApi.previewInvite>
  > | null>(null);

  useEffect(() => {
    if (!inviteToken) return;
    setMode("signup");
    authApi
      .previewInvite(inviteToken)
      .then((preview) => {
        setInvite(preview);
        // Prefill the address the invite names. It is the only one that will
        // be accepted, so making somebody type it is a trap, not a check.
        if (preview.state === "pending" && preview.email) setEmail(preview.email);
      })
      .catch(() => setInvite({ state: "unknown", detail: "That invite link is not valid." }));
  }, [inviteToken]);

  const joining = Boolean(inviteToken) && invite?.state === "pending";

  const routeForRole = (r: UserRole) => (r === "candidate" ? "/workspace" : "/employer");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      // Three acts, not two. Joining an organisation somebody invited you
      // to is its own endpoint: it takes no role and no organisation name
      // because the invite decides both, and it is rate limited far more
      // loosely because it needs a token an admin created.
      const user =
        mode === "login"
          ? await login(email || username, password)
          : joining
            ? await join({ email, username, password, invite_token: inviteToken })
            : await signup({
                email,
                username,
                password,
                role,
                organization_name: role === "employer_admin" ? orgName : undefined,
              });
      navigate(routeForRole(user.role));
    } catch (err: any) {
      setError(err?.response?.data?.detail || "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative min-h-screen overflow-hidden bg-[var(--background)]">
      <div className="bg-grid pointer-events-none absolute inset-0 opacity-60" />

      <div className="absolute right-5 top-5 z-10">
        <ThemeToggle />
      </div>

      <div className="relative mx-auto flex min-h-screen max-w-6xl items-center justify-center gap-16 px-6 lg:justify-between">
        {/* Left rail — brand & value (desktop only) */}
        <div className="hidden max-w-md flex-1 lg:block animate-fade-in">
          <button onClick={() => navigate("/")} className="mb-8 flex items-center gap-2.5">
            <BrandMark size={28} />
            <span className="text-lg font-semibold tracking-tight text-[var(--text)]">
              Interview Assistant
            </span>
          </button>
          <h1 className="text-3xl font-semibold leading-tight tracking-tight text-[var(--text)]">
            Assessments that measure what actually matters.
          </h1>
          <p className="mt-4 text-md leading-relaxed text-[var(--text-secondary)]">
            Build proctored interviews, run candidates through a secure workspace, and review
            structured scoring — or just practice with unlimited AI mock interviews.
          </p>
          <ul className="mt-8 space-y-3">
            {[
              "Multi-modal scoring: speech, code, body language",
              "Proctored, confidential candidate workspace",
              "Recruiter decision panel with auto-comms",
            ].map((f) => (
              <li key={f} className="flex items-center gap-3 text-sm text-[var(--text-secondary)]">
                <span className="flex h-5 w-5 items-center justify-center rounded-[var(--radius-pill)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)] text-xs">
                  ✓
                </span>
                {f}
              </li>
            ))}
          </ul>
        </div>

        {/* Form panel */}
        <div className="w-full max-w-md flex-1 animate-scale-in">
          <div className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-8 shadow-[var(--shadow-lg)]">
            <div className="mb-6">
              <h2 className="text-2xl font-semibold tracking-tight text-[var(--text)]">
                {mode === "login" ? "Welcome back" : "Create your account"}
              </h2>
              <p className="mt-1 text-sm text-[var(--text-muted)]">
                {mode === "login"
                  ? "Sign in to continue to your workspace"
                  : "Get started as a candidate or an employer"}
              </p>
            </div>

            {/* What is being joined, and by whom. Shown before the form so
                somebody who was forwarded a link that is not for them learns
                it here rather than after filling in a password. */}
            {inviteToken && invite && (
              <div
                className={
                  invite.state === "pending"
                    ? "mb-5 rounded-[var(--radius-panel)] border border-[var(--accent)] bg-[var(--accent-soft)] px-4 py-3"
                    : "mb-5 rounded-[var(--radius-panel)] border border-[var(--error)] bg-[var(--error-soft)] px-4 py-3"
                }
                data-testid="invite-banner"
                role={invite.state === "pending" ? undefined : "alert"}
              >
                {invite.state === "pending" ? (
                  <>
                    <p className="flex items-center gap-1.5 text-sm font-medium text-[var(--accent-on-soft)]">
                      <UserCheck size={14} aria-hidden />
                      Joining {invite.org_name} as{" "}
                      {invite.role === "employer_admin" ? "an admin" : "a reviewer"}
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-[var(--accent-on-soft)]">
                      This invite is for {invite.email}. Signing up with any other address
                      will not work.
                    </p>
                  </>
                ) : (
                  <p className="text-sm text-[var(--error)]">
                    {invite.detail || "That invite link is not valid."}
                  </p>
                )}
              </div>
            )}

            {mode === "signup" && !joining && (
              <div className="mb-5 grid grid-cols-2 gap-2">
                {([
                  { r: "candidate", label: "Candidate", icon: <User size={15} /> },
                  { r: "employer_admin", label: "Employer", icon: <Briefcase size={15} /> },
                ] as const).map((opt) => (
                  <button
                    key={opt.r}
                    type="button"
                    onClick={() => setRole(opt.r)}
                    className={`flex items-center justify-center gap-2 rounded-[var(--radius-control)] border px-3 py-2.5 text-sm font-medium transition-[background-color,border-color,color,box-shadow,transform] ${
                      role === opt.r
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text)]"
                    }`}
                  >
                    {opt.icon}
                    {opt.label}
                  </button>
                ))}
              </div>
            )}

            {/*
              Every field carries an id and every Label an htmlFor. They did
              not: Label and Input are siblings here rather than nested, so
              without the pairing a screen reader announced each box as "edit
              text" with no name at all — on the one form nobody can skip.
              The primitives' own a11y tests pass, because they test the
              primitives in isolation and the association is the caller's job.
            */}
            <form onSubmit={handleSubmit} className="space-y-4">
              {/*
                Signup only. In login mode the field below already asks for
                an email or a username and is bound to the same state, so
                rendering this one as well put two boxes on the sign-in form
                with the same placeholder, editing the same value, under
                different labels — and the first of them typed="email", which
                rejects the username the second one invites. Nothing tested
                the sign-in form, so nothing noticed.
              */}
              {mode === "signup" && (
                <div>
                  <Label htmlFor="auth-email">Email</Label>
                  <Input
                    id="auth-email"
                    type="email"
                    placeholder="you@company.com"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    required
                    autoComplete="email"
                  />
                </div>
              )}

              {mode === "signup" && (
                <div>
                  <Label htmlFor="auth-username">Username</Label>
                  <Input
                    id="auth-username"
                    placeholder="janedoe"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                    autoComplete="username"
                  />
                </div>
              )}

              {mode === "signup" && role === "employer_admin" && !joining && (
                <div>
                  <Label htmlFor="auth-org">Organization</Label>
                  <Input
                    id="auth-org"
                    placeholder="Acme Inc."
                    value={orgName}
                    onChange={(e) => setOrgName(e.target.value)}
                    required
                  />
                </div>
              )}

              <div>
                <Label htmlFor="auth-identifier">
                  {mode === "login" ? "Email or username" : "Password"}
                </Label>
                <Input
                  id="auth-identifier"
                  type={mode === "login" ? "text" : "password"}
                  placeholder={mode === "login" ? "you@company.com or janedoe" : "At least 8 characters"}
                  value={mode === "login" ? email : password}
                  onChange={(e) => (mode === "login" ? setEmail(e.target.value) : setPassword(e.target.value))}
                  required
                  autoComplete={mode === "login" ? "username" : "new-password"}
                  minLength={mode === "login" ? undefined : 8}
                />
              </div>

              {mode === "login" && (
                <div>
                  <Label htmlFor="auth-password">Password</Label>
                  <Input
                    id="auth-password"
                    type="password"
                    placeholder="Your password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    autoComplete="current-password"
                  />
                </div>
              )}

              {error && (
                <p className="rounded-[var(--radius-control)] bg-[var(--error-soft)] px-3 py-2 text-sm text-[var(--error)]">
                  {error}
                </p>
              )}

              <Button type="submit" loading={busy} className="w-full" size="lg" rightIcon={<ArrowRight size={16} />}>
                {mode === "login" ? "Sign in" : "Create account"}
              </Button>
            </form>

            <p className="mt-6 text-center text-sm text-[var(--text-muted)]">
              {mode === "login" ? "Don't have an account?" : "Already have an account?"}{" "}
              <button
                onClick={() => {
                  setMode(mode === "login" ? "signup" : "login");
                  setError("");
                }}
                className="font-medium text-[var(--link)] transition-colors hover:text-[var(--accent-hover)]"
              >
                {mode === "login" ? "Sign up" : "Sign in"}
              </button>
            </p>
          </div>

          <p className="mt-5 text-center text-sm text-[var(--text-muted)]">
            or{" "}
            <button onClick={() => navigate("/")} className="font-medium text-[var(--text-secondary)] underline-offset-4 hover:underline">
              continue with a free mock interview
            </button>
          </p>
        </div>
      </div>
    </div>
  );
}
