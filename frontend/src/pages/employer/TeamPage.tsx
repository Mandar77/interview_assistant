/**
 * TeamPage — who is in the organisation, and how a colleague joins it.
 * Location: frontend/src/pages/employer/TeamPage.tsx
 *
 * Before this, an organisation could only ever have one user: signup created
 * a brand-new org for every employer admin and gave everybody else no org at
 * all. That made two shipped features unreachable rather than merely unused —
 * the scorecard's "you cannot read another reviewer's review until you file
 * your own", and blind review's "the name lifts per reviewer". Both need two
 * people in one org.
 *
 * The one thing this screen must get right
 * ----------------------------------------
 * **The link is shown once.** Only the token's digest is stored, so there is
 * no way to show it again — the honest design is to say so plainly at the
 * moment it appears, rather than let somebody close the dialog and go looking
 * for it. Reissuing is the recovery, and it is one click.
 *
 * Nothing here is optimistic. An invite only appears in the list once the
 * server has it, because a row that might not exist is worse than a short
 * wait on a screen nobody watches for long.
 */

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Mail, ShieldCheck, Trash2, UserPlus } from "lucide-react";

import { authApi, type OrgInvite, type OrgMember } from "../../api/platform";
import { useAuth } from "../../auth/AuthContext";
import AppShell from "../../ui/AppShell";
import { Badge, Button, Input, Select, Skeleton } from "../../ui";
import { useSkeletonHandoff } from "../../ui/useSkeletonHandoff";
import { EMPLOYER_NAV } from "./nav";

const STATE_TONE: Record<string, "success" | "warning" | "neutral"> = {
  pending: "success",
  accepted: "neutral",
  revoked: "warning",
  expired: "warning",
};

const ROLE_LABELS: Record<string, string> = {
  employer_admin: "Admin",
  employer_member: "Reviewer",
};

const roleLabel = (r: string) => ROLE_LABELS[r] ?? r.replace(/_/g, " ");

export default function TeamPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "employer_admin";

  const [members, setMembers] = useState<OrgMember[]>([]);
  const [invites, setInvites] = useState<OrgInvite[]>([]);
  const [loading, setLoading] = useState(true);
  const handoff = useSkeletonHandoff(loading);
  const [error, setError] = useState("");

  const [email, setEmail] = useState("");
  const [role, setRole] = useState("employer_member");
  const [sending, setSending] = useState(false);
  /** The one-time link, held only in this component's state. */
  const [fresh, setFresh] = useState<{ email: string; url: string } | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setMembers(await authApi.members());
      // Only an admin may read the invite list; a reviewer gets the member
      // list and nothing else, so the 403 is expected rather than an error.
      setInvites(isAdmin ? await authApi.invites() : []);
    } catch {
      setError("Could not load your team.");
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void load();
  }, [load]);

  const invite = async () => {
    if (!email.trim()) return;
    setSending(true);
    setError("");
    setCopied(false);
    try {
      const made = await authApi.createInvite(email.trim(), role);
      setFresh({
        email: made.invite.email,
        url: `${window.location.origin}/signup?invite=${encodeURIComponent(made.token)}`,
      });
      setEmail("");
      await load();
    } catch (e: any) {
      setError(e?.response?.data?.detail || "Could not create that invite.");
    } finally {
      setSending(false);
    }
  };

  const revoke = async (id: string) => {
    setError("");
    try {
      await authApi.revokeInvite(id);
      await load();
    } catch (e: any) {
      setError(e?.response?.data?.detail || "Could not cancel that invite.");
    }
  };

  const copy = async () => {
    if (!fresh) return;
    try {
      await navigator.clipboard.writeText(fresh.url);
      setCopied(true);
    } catch {
      // Clipboard permission can be refused; the link is on screen and
      // selectable either way, so this is not worth an error state.
    }
  };

  return (
    <AppShell nav={EMPLOYER_NAV} title="Team">
      <h1 className="mb-1 text-2xl font-semibold tracking-tight text-[var(--text)]">Team</h1>
      <p className="mb-5 text-sm leading-relaxed text-[var(--text-muted)]">
        Everyone here can review candidates. A second reviewer is what makes independent
        scorecards and blind review mean anything — until somebody else has filed their own
        review, nobody can read yours.
      </p>

      {error && (
        <p className="mb-4 text-sm text-[var(--error)]" role="alert">
          {error}
        </p>
      )}

      {handoff.pending ? (
        handoff.placeholder && (
          <div className="space-y-3">
            <Skeleton className="h-24" />
            <Skeleton className="h-32" />
          </div>
        )
      ) : (
        <div className="space-y-6">
          {isAdmin && (
            <div className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] px-5 py-4 shadow-[var(--shadow-sm)]">
              <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-[var(--text-secondary)]">
                <UserPlus size={14} aria-hidden /> Invite someone
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  type="email"
                  aria-label="Email address"
                  placeholder="colleague@company.com"
                  className="min-w-56 flex-1"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
                <Select
                  aria-label="Role"
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  className="w-auto"
                >
                  <option value="employer_member">Reviewer</option>
                  <option value="employer_admin">Admin</option>
                </Select>
                <Button onClick={invite} loading={sending} disabled={!email.trim()}>
                  Create invite
                </Button>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">
                A reviewer can read candidates and file reviews. An admin can also invite
                people. The link works once, only for that address, and expires in 7 days.
              </p>

              {/* Shown once, and the page says so rather than letting somebody
                  close this and go looking for it later. */}
              {fresh && (
                <div
                  className="mt-4 rounded-[var(--radius-panel)] border border-[var(--accent)] bg-[var(--accent-soft)] px-4 py-3"
                  data-testid="fresh-invite"
                >
                  <p className="text-sm font-medium text-[var(--accent-on-soft)]">
                    Send this link to {fresh.email}
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--accent-on-soft)]">
                    This is the only time it will be shown — only a fingerprint of it is
                    stored. If you lose it, cancel the invite and make another.
                  </p>
                  <div className="mt-2.5 flex items-center gap-2">
                    <code className="min-w-0 flex-1 truncate rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-secondary)]">
                      {fresh.url}
                    </code>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={copy}
                      leftIcon={copied ? <Check size={14} /> : <Copy size={14} />}
                    >
                      {copied ? "Copied" : "Copy"}
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="overflow-hidden rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-sm)]">
            <h2 className="border-b border-[var(--border)] px-5 py-3 text-sm font-semibold text-[var(--text-secondary)]">
              Members
            </h2>
            <ul className="divide-y divide-[var(--border)]" data-testid="members">
              {members.map((m) => (
                <li key={m.id} className="flex items-center justify-between px-5 py-3">
                  <span className="min-w-0">
                    <span className="text-sm font-medium text-[var(--text)]">
                      {m.full_name || m.username}
                    </span>
                    {m.is_you && (
                      <span className="ml-2 text-xs text-[var(--text-muted)]">you</span>
                    )}
                    <span className="block text-xs text-[var(--text-muted)]">{m.username}</span>
                  </span>
                  <Badge tone={m.role === "employer_admin" ? "accent" : "neutral"}>
                    {m.role === "employer_admin" && <ShieldCheck size={11} aria-hidden />}
                    {roleLabel(m.role)}
                  </Badge>
                </li>
              ))}
            </ul>
            {members.length === 1 && (
              <p className="border-t border-[var(--border)] px-5 py-3 text-xs leading-relaxed text-[var(--text-muted)]">
                You are the only person here. Independent scorecards and blind review have
                nothing to withhold until somebody else can review too.
              </p>
            )}
          </div>

          {isAdmin && invites.length > 0 && (
            <div className="overflow-hidden rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-sm)]">
              <h2 className="border-b border-[var(--border)] px-5 py-3 text-sm font-semibold text-[var(--text-secondary)]">
                Invites
              </h2>
              <ul className="divide-y divide-[var(--border)]" data-testid="invites">
                {invites.map((i) => (
                  <li key={i.id} className="flex items-center justify-between gap-3 px-5 py-3">
                    <span className="min-w-0">
                      <span className="flex items-center gap-1.5 text-sm text-[var(--text)]">
                        <Mail size={13} className="text-[var(--text-muted)]" aria-hidden />
                        {i.email}
                      </span>
                      <span className="block text-xs text-[var(--text-muted)]">
                        {roleLabel(i.role)} ·{" "}
                        {i.state === "pending"
                          ? `expires ${new Date(i.expires_at).toLocaleDateString()}`
                          : i.state}
                      </span>
                    </span>
                    <span className="flex shrink-0 items-center gap-2">
                      <Badge tone={STATE_TONE[i.state] ?? "neutral"}>{i.state}</Badge>
                      {i.state === "pending" && (
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`Cancel the invite to ${i.email}`}
                          onClick={() => revoke(i.id)}
                        >
                          <Trash2 size={14} />
                        </Button>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </AppShell>
  );
}
