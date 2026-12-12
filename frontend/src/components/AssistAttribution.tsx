/**
 * What the employer is told about your assistant use.
 * Location: frontend/src/components/AssistAttribution.tsx
 *
 * Shown to the candidate, after submitting, about themselves.
 *
 * The recruiter panel renders a percentage next to this candidate's name,
 * produced by a measure that cannot distinguish reading the agent's code
 * and understanding it from pasting it blind. The candidate is the only
 * person who can answer that, and until now they could not see the number
 * they were being asked to answer for. A record about someone that they
 * cannot inspect is a different product from this one.
 *
 * So this renders the same object `RecruiterPanel` renders, with the same
 * caveats, phrased in the second person. Not a summary of it: the lines
 * themselves are here, because a share with nothing under it is something
 * you can only accept or deny.
 */

import { useEffect, useState } from "react";
import { Bot } from "lucide-react";
import { getAttemptAttribution } from "../api/assist";
import type { AiUsage } from "../api/platform";

export default function AssistAttribution({ attemptId }: { attemptId: string }) {
  const [usage, setUsage] = useState<AiUsage | null>(null);

  useEffect(() => {
    let live = true;
    getAttemptAttribution(attemptId)
      .then((u) => live && setUsage(u))
      // Silent. This is context on a result the candidate already has; a
      // failure here must not turn a successful submission into a page
      // that looks broken.
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [attemptId]);

  // No assistant was offered, or nothing was recorded. Saying "0% came from
  // the assistant" here would be a claim about evidence nobody collected.
  if (!usage?.available) return null;

  const share = usage.overall_agent_share;
  const attributed = (usage.per_question ?? []).filter(
    (q) => q.agent_share !== null && q.matched_lines > 0,
  );

  return (
    <div
      className="mt-6 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3 text-left"
      data-testid="assist-attribution"
    >
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
          What the employer sees
        </p>
        {usage.used && (
          <span className="inline-flex items-center gap-1.5 text-sm">
            <Bot size={14} className="text-[var(--text-muted)]" aria-hidden />
            <span
              className={
                usage.notable ? "text-[var(--warning)]" : "text-[var(--text-secondary)]"
              }
            >
              {share === null
                ? `${usage.total_turns} messages`
                : `${Math.round(share * 100)}% agent`}
            </span>
          </span>
        )}
      </div>

      {!usage.used ? (
        // Offered and declined. Worth saying out loud, because it is a
        // point in the candidate's favour and they cannot otherwise tell
        // it was noticed.
        <p className="mt-2 text-sm text-[var(--text-secondary)]">
          The assistant was available and you did not use it. The employer sees that
          too.
        </p>
      ) : (
        <>
          <p className="mt-2 text-sm text-[var(--text-secondary)]">
            You sent {usage.total_turns} message{usage.total_turns === 1 ? "" : "s"} to
            the assistant
            {usage.by_mode
              ? ` (${Object.entries(usage.by_mode)
                  .map(([mode, n]) => `${n} ${mode}`)
                  .join(", ")})`
              : ""}
            .
          </p>

          {attributed.map((q) => (
            <div key={q.question_id ?? "unknown"} className="mt-2.5">
              <p className="text-sm text-[var(--text)]">
                {Math.round((q.agent_share ?? 0) * 100)}% of the code you submitted
                matched the assistant&rsquo;s output ({q.matched_lines} of{" "}
                {q.submitted_lines} lines).
              </p>
              {q.examples?.length > 0 && (
                <ul className="mt-1 space-y-0.5">
                  {q.examples.map((line, i) => (
                    <li
                      key={i}
                      className="truncate font-mono text-xs text-[var(--text-muted)]"
                    >
                      {line}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}

          {(usage.redactions ?? 0) > 0 && (
            <p className="mt-2.5 text-xs leading-relaxed text-[var(--text-muted)]">
              {usage.redactions} request{usage.redactions === 1 ? "" : "s"} asked for code
              in a mode that does not write it. Those were refused, and the employer sees
              that they were asked.
            </p>
          )}
        </>
      )}

      {/* The same caveats the reviewer is given. Showing the candidate a
          confident number and the reviewer a hedged one would be the worse
          half of transparency. */}
      <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
        Matching is line-by-line and approximate: renaming variables lowers it, shared
        boilerplate raises it, and it cannot tell someone who read and understood the
        code from someone who pasted it. Using the assistant was allowed — what the
        employer weighs it against is how well you explained the code afterwards.
      </p>
    </div>
  );
}
