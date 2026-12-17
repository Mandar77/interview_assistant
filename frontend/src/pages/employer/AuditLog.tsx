/**
 * AuditLog — who did what, and when.
 * Location: frontend/src/pages/employer/AuditLog.tsx
 *
 * `docs/EXTENSION_ROADMAP.md` listed an audit log among Phase 9's core tables
 * and nothing was ever written. Everything an employer does to a candidate's
 * record — publishing an assessment, assigning it, advancing or rejecting
 * somebody — happened and left no trace beyond the row it changed. "Who
 * rejected this candidate, and when" had no answer.
 *
 * Two things this screen is careful about
 * ---------------------------------------
 * **The total is the whole log, not the page.** A page showing 200 of 4,000
 * that reported "200 entries" would tell a reader the log is 200 long, which
 * is the one number an audit log must never get wrong.
 *
 * **The filter is built from what is actually there.** A dropdown of every
 * action the backend knows about would offer twelve options, eleven of which
 * return nothing, and leave a reader unsure whether they had mis-filtered or
 * whether it genuinely never happened.
 */

import { useCallback, useEffect, useState } from "react";
import { ScrollText } from "lucide-react";

import { recruiterApi, type AuditListing } from "../../api/platform";
import { Select, Skeleton } from "../../ui";
import { useSkeletonHandoff } from "../../ui/useSkeletonHandoff";

/** Entries fetched per page. The backend caps at 1,000 regardless. */
const PAGE_SIZE = 200;

/** `detail` rendered as one short line. Values are already bounded server-side. */
function detailLine(detail: Record<string, unknown>): string {
  return Object.entries(detail ?? {})
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.join(", ") : v}`)
    .join(" · ");
}

export default function AuditLog() {
  const [listing, setListing] = useState<AuditListing | null>(null);
  const [loading, setLoading] = useState(true);
  const handoff = useSkeletonHandoff(loading);
  const [error, setError] = useState("");
  const [action, setAction] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setListing(await recruiterApi.audit({ action: action || undefined, limit: PAGE_SIZE }));
    } catch {
      setError("Could not load the audit log.");
    } finally {
      setLoading(false);
    }
  }, [action]);

  useEffect(() => {
    void load();
  }, [load]);

  if (handoff.pending) return handoff.placeholder ? <Skeleton className="h-48" /> : null;

  if (error) {
    return (
      <p className="text-sm text-[var(--error)]" role="alert">
        {error}
      </p>
    );
  }

  return (
    <div data-testid="audit-log">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-secondary)]">
            <ScrollText size={14} aria-hidden /> Activity
          </h2>
          <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">
            Every change to an assessment, an assignment or a candidate's record. Entries
            name who and what, never a candidate's answers or address.
          </p>
        </div>
        {/* Built from the actions actually present. A list of everything the
            backend knows about would offer options that return nothing and
            leave a reader unsure whether they mis-filtered. */}
        {listing && listing.actions.length > 1 && (
          <Select
            aria-label="Action"
            value={action}
            onChange={(e) => setAction(e.target.value)}
            className="w-auto"
          >
            <option value="">All activity</option>
            {listing.actions.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </Select>
        )}
      </div>

      {!listing || listing.entries.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--text-muted)]">
          {action
            ? "Nothing of that kind has happened yet. Choose All activity above."
            : "Nothing has happened yet. Creating or publishing an assessment will show up here."}
        </p>
      ) : (
        <>
          <ul className="divide-y divide-[var(--border)]" data-testid="audit-entries">
            {listing.entries.map((entry, i) => (
              <li key={`${entry.at}-${i}`} className="flex items-start gap-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-[var(--text)]">
                    <span className="font-medium">{entry.actor_username ?? "Someone"}</span>{" "}
                    <span className="text-[var(--text-secondary)]">{entry.description}</span>
                  </p>
                  {detailLine(entry.detail) && (
                    <p
                      className="mt-0.5 text-xs text-[var(--text-muted)]"
                      data-testid="audit-detail"
                    >
                      {detailLine(entry.detail)}
                    </p>
                  )}
                </div>
                <time
                  className="shrink-0 text-xs text-[var(--text-muted)]"
                  dateTime={entry.at}
                >
                  {new Date(entry.at).toLocaleString()}
                </time>
              </li>
            ))}
          </ul>

          {/* The one number an audit log must never get wrong. */}
          <p className="mt-3 text-xs text-[var(--text-muted)]" data-testid="audit-total">
            {listing.entries.length === listing.total
              ? `${listing.total} entr${listing.total === 1 ? "y" : "ies"}.`
              : `Showing the most recent ${listing.entries.length} of ${listing.total}.`}
          </p>
        </>
      )}
    </div>
  );
}
