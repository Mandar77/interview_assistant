/**
 * InsightsPage — what the org's assessments are actually doing.
 * Location: frontend/src/pages/employer/InsightsPage.tsx
 *
 * Everything this product measures was readable one candidate at a time and
 * nowhere in aggregate. `/progress` looks like it answers this and does not:
 * it reads the candidate's own practice sessions out of their browser's
 * localStorage and has never had anything to do with an employer.
 *
 * The rule every figure on this page follows
 * ------------------------------------------
 * **A percentage never appears without its denominator, and absence is never
 * zero.** An aggregate hides the rows it was computed over, which is exactly
 * what makes one easy to misread, so the counts are on screen beside the
 * rates and the three "we did not measure this" cases are rendered as their
 * own thing rather than folded into a zero:
 *
 *   * attempts nobody was watching sit outside the integrity breakdown;
 *   * assessments that never asked for a defence contribute nothing to it;
 *   * attempts that finished without a score are counted, not averaged in.
 *
 * There is no pass rate. Nothing in this product defines a passing score and
 * inventing a threshold here would put a fabricated number on the most
 * quotable page in the app. The advance rate is a count of decisions somebody
 * actually made, over the people they actually looked at.
 */

import { useCallback, useEffect, useState } from "react";
import { BarChart3, ShieldQuestion } from "lucide-react";

import {
  assessmentApi,
  recruiterApi,
  type Assessment,
  type OrgInsights,
} from "../../api/platform";
import AuditLog from "./AuditLog";
import AppShell from "../../ui/AppShell";
import { Button, Card, EmptyState, ErrorState, Select, Skeleton } from "../../ui";
import { EMPLOYER_NAV } from "./nav";
import { cn, getScoreColor } from "../../lib/utils";

const FLAG_LABELS: Record<string, string> = {
  tab_switch: "Tab switch",
  fullscreen_exit: "Fullscreen exit",
  face_lost: "Face lost",
  multi_face_detected: "Multiple faces",
  mic_muted: "Mic muted",
  permission_revoked: "Permission revoked",
  copy_blocked: "Copy blocked",
  paste_blocked: "Paste blocked",
};

const DEFENCE_STATUS_LABELS: Record<string, string> = {
  completed: "Answered",
  pending: "Not done",
  skipped: "Skipped",
  not_applicable: "Nothing to defend",
};

const flagLabel = (type: string) =>
  FLAG_LABELS[type] ?? type.replace(/_/g, " ");

/** A headline number with the thing it is a number OF underneath it. */
function Stat({
  label,
  value,
  sub,
  tone,
}: {
  label: string;
  value: string | number;
  sub?: string;
  tone?: string;
}) {
  return (
    <Card className="px-5 py-4">
      <p className="text-sm text-[var(--text-muted)]">{label}</p>
      <p
        className="mt-1 font-mono text-2xl font-semibold text-[var(--text)]"
        style={tone ? { color: tone } : undefined}
      >
        {value}
      </p>
      {sub && <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">{sub}</p>}
    </Card>
  );
}

/**
 * One funnel stage.
 *
 * Scaled against the widest stage rather than against the one above it. A
 * stage can exceed the one before it — an attempt whose assignment row was
 * deleted still happened — and a bar that assumed otherwise would render
 * past its track and quietly imply the data is impossible rather than
 * showing what was counted.
 */
export function FunnelRow({
  label,
  count,
  of,
  note,
}: {
  label: string;
  count: number;
  of: number;
  note?: string;
}) {
  const width = of > 0 ? Math.min(100, (count / of) * 100) : 0;
  return (
    <div data-testid={`funnel-${label.toLowerCase()}`}>
      <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
        <span className="text-[var(--text-secondary)]">{label}</span>
        <span className="tabular font-medium text-[var(--text)]">
          {count}
          {note && <span className="ml-2 text-xs font-normal text-[var(--text-muted)]">{note}</span>}
        </span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-[var(--radius-pill)] bg-[var(--surface-3)]">
        <div
          data-testid="funnel-bar"
          className="h-full rounded-[var(--radius-pill)] bg-[var(--accent)] transition-[width] duration-500"
          style={{ width: `${width}%` }}
        />
      </div>
    </div>
  );
}

/** The score distribution, with the same bucketing the drawer uses. */
function Distribution({ buckets }: { buckets: OrgInsights["scores"]["distribution"] }) {
  const tallest = Math.max(...buckets.map((b) => b.count), 1);
  return (
    <>
      <div
        className="flex h-24 items-end gap-0.5"
        role="img"
        aria-label={`Score distribution across ${buckets.reduce((a, b) => a + b.count, 0)} scored attempts`}
      >
        {buckets.map((b) => (
          <div
            key={b.from}
            data-testid="insights-bucket"
            title={`${b.from}–${b.to}: ${b.count}`}
            className="flex-1 rounded-t-[2px] bg-[var(--accent-soft)]"
            // A zero-count bucket keeps a hairline, so a gap in the
            // distribution reads as empty rather than as the chart stopping.
            style={{ height: `${Math.max(3, (b.count / tallest) * 100)}%` }}
          />
        ))}
      </div>
      <div className="mt-1 flex justify-between text-2xs text-[var(--text-muted)]">
        <span>0</span>
        <span>100</span>
      </div>
    </>
  );
}

export default function InsightsPage() {
  const [data, setData] = useState<OrgInsights | null>(null);
  const [assessments, setAssessments] = useState<Assessment[]>([]);
  const [scope, setScope] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async (assessmentId: string) => {
    setLoading(true);
    setError("");
    try {
      setData(await recruiterApi.analytics(assessmentId || undefined));
    } catch {
      setError("Could not load your figures.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    assessmentApi.list().then(setAssessments).catch(() => setAssessments([]));
  }, []);

  useEffect(() => {
    void load(scope);
  }, [load, scope]);

  const filter = (
    <Select
      aria-label="Assessment"
      value={scope}
      onChange={(e) => setScope(e.target.value)}
      className="w-auto min-w-48"
    >
      <option value="">All assessments</option>
      {assessments.map((a) => (
        <option key={a.id} value={a.id}>
          {a.title}
        </option>
      ))}
    </Select>
  );

  return (
    <AppShell nav={EMPLOYER_NAV} title="Insights">
      <h1 className="mb-1 text-2xl font-semibold tracking-tight text-[var(--text)]">Insights</h1>
      <p className="mb-4 text-sm text-[var(--text-muted)]">
        How your assessments are doing, across every candidate rather than one at a time.
      </p>

      <div className="mb-5">{filter}</div>

      {loading ? (
        <div className="space-y-4">
          <Skeleton className="h-24" />
          <Skeleton className="h-48" />
        </div>
      ) : error ? (
        <ErrorState
          title="Figures unavailable"
          description={error}
          action={
            <Button variant="secondary" onClick={() => void load(scope)}>
              Try again
            </Button>
          }
        />
      ) : !data || data.totals.started === 0 ? (
        <EmptyState
          icon={<BarChart3 size={22} />}
          title="Nothing to report yet"
          description={
            scope
              ? "Nobody has started this assessment. Choose another, or All, above."
              : "Once candidates start the assessments you've assigned, their figures appear here."
          }
        />
      ) : (
        <div className="space-y-6">
          {/* What these numbers are about. An unfiltered page mixing three
              screens of different difficulty has a median that means less
              than it looks, so the page says so rather than leaving a
              reader to work it out. */}
          <p className="text-sm text-[var(--text-muted)]" data-testid="insights-scope">
            {data.scope.assessment_title
              ? `${data.scope.assessment_title} only.`
              : `Across ${data.scope.assessments} assessment${
                  data.scope.assessments === 1 ? "" : "s"
                }. Scores from different assessments are on different scales — filter to one to compare them.`}
          </p>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Stat
              label="Submitted"
              value={data.totals.submitted}
              sub={`of ${data.totals.invited} invited${
                data.totals.expired > 0 ? ` · ${data.totals.expired} ran out of time` : ""
              }`}
            />
            <Stat
              label="Awaiting a decision"
              value={data.outcomes.pending}
              sub={
                data.outcomes.decided > 0
                  ? `${data.outcomes.decided} decided so far`
                  : "nobody has been reviewed yet"
              }
            />
            <Stat
              label="Median score"
              value={data.scores.median === null ? "—" : Math.round(data.scores.median)}
              tone={data.scores.median === null ? undefined : getScoreColor(data.scores.median)}
              sub={
                data.scores.median === null
                  ? "nothing scored yet"
                  : `over ${data.scores.scored} scored${
                      data.scores.unscored > 0 ? ` · ${data.scores.unscored} unscored` : ""
                    }`
              }
            />
            <Stat
              label="Advanced"
              value={
                data.outcomes.advance_rate === null
                  ? "—"
                  : `${Math.round(data.outcomes.advance_rate)}%`
              }
              sub={
                data.outcomes.advance_rate === null
                  ? "no decisions to divide by"
                  : `of the ${data.outcomes.decided} people reviewed`
              }
            />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="px-5 py-4">
              <h2 className="mb-3 text-sm font-semibold text-[var(--text-secondary)]">
                From invitation to decision
              </h2>
              <div className="space-y-3">
                {(
                  [
                    ["Invited", data.totals.invited, undefined],
                    ["Started", data.totals.started, undefined],
                    [
                      "Submitted",
                      data.totals.submitted,
                      data.totals.expired > 0
                        ? `${data.totals.expired} expired`
                        : undefined,
                    ],
                    ["Reviewed", data.totals.reviewed, undefined],
                  ] as [string, number, string | undefined][]
                ).map(([label, count, note]) => (
                  <FunnelRow
                    key={label}
                    label={label}
                    count={count}
                    of={Math.max(
                      data.totals.invited,
                      data.totals.started,
                      data.totals.submitted,
                      data.totals.reviewed,
                    )}
                    note={note}
                  />
                ))}
              </div>
            </Card>

            <Card className="px-5 py-4">
              <h2 className="mb-3 text-sm font-semibold text-[var(--text-secondary)]">
                Scores
              </h2>
              {data.scores.distribution.length === 0 ? (
                <p className="text-sm text-[var(--text-muted)]">
                  Nothing has been scored yet.
                </p>
              ) : (
                <>
                  <Distribution buckets={data.scores.distribution} />
                  <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                    {data.scores.lowest !== null && data.scores.highest !== null && (
                      <>
                        Lowest {Math.round(data.scores.lowest)}, highest{" "}
                        {Math.round(data.scores.highest)}, over {data.scores.scored} scored
                        {data.scores.unscored > 0 && (
                          <> — {data.scores.unscored} finished without a score</>
                        )}
                        .
                      </>
                    )}
                  </p>
                </>
              )}
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            {/* Integrity. "Not monitored" is its own row and sits outside
                the levels, because an attempt nobody was watching cannot
                produce a proctoring event and reporting it as clean is the
                most misleading thing this page could do. */}
            <Card className="px-5 py-4" data-testid="insights-integrity">
              <h2 className="mb-1 text-sm font-semibold text-[var(--text-secondary)]">
                Integrity
              </h2>
              <p className="mb-3 text-xs leading-relaxed text-[var(--text-muted)]">
                A flag is a reason to look, not a finding. None of this affects a score.
              </p>

              {data.integrity.monitored === 0 ? (
                <p className="flex items-start gap-2 text-sm text-[var(--text-secondary)]">
                  <ShieldQuestion size={15} className="mt-0.5 shrink-0" aria-hidden />
                  {data.integrity.not_monitored > 0
                    ? `None of these ${data.integrity.not_monitored} attempts had proctoring switched on, so there is nothing to report. That is not the same as a clean result.`
                    : "No submitted attempts yet."}
                </p>
              ) : (
                <>
                  <p className="text-sm text-[var(--text-secondary)]">
                    {data.integrity.flagged} of {data.integrity.monitored} monitored attempts
                    were flagged for review.
                  </p>
                  {data.integrity.not_monitored > 0 && (
                    <p className="mt-1 text-xs text-[var(--text-muted)]">
                      A further {data.integrity.not_monitored} had no proctoring switched on
                      and are not counted above — not monitored is not the same as clean.
                    </p>
                  )}
                  {data.integrity.signals.length > 0 && (
                    <ul className="mt-3 space-y-2">
                      {data.integrity.signals.map((s) => (
                        <li key={s.type}>
                          <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
                            <span className="text-[var(--text-secondary)]">
                              {flagLabel(s.type)}
                            </span>
                            <span className="tabular text-xs text-[var(--text-muted)]">
                              {s.attempts} of {data.integrity.monitored}
                            </span>
                          </div>
                          <div className="h-1 overflow-hidden rounded-[var(--radius-pill)] bg-[var(--surface-3)]">
                            <div
                              className="h-full rounded-[var(--radius-pill)] bg-[var(--warning)] transition-[width] duration-500"
                              style={{ width: `${s.share ?? 0}%` }}
                            />
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                    Each row counts attempts in which a signal fired at least once, not how
                    many times it fired. One restless candidate is one attempt.
                  </p>
                </>
              )}
            </Card>

            {/* The defence. Attempts at assessments that never asked are not
                in here at all -- counting them would turn every unaided
                screen into a candidate who refused to explain themselves. */}
            <Card className="px-5 py-4" data-testid="insights-defence">
              <h2 className="mb-1 text-sm font-semibold text-[var(--text-secondary)]">
                Explaining their own code
              </h2>
              <p className="mb-3 text-xs leading-relaxed text-[var(--text-muted)]">
                The one measurement here about a person rather than a browser.
              </p>

              {data.defence.asked === 0 ? (
                <p className="text-sm text-[var(--text-secondary)]">
                  None of these assessments asked candidates to account for their code. Turn
                  it on in the assessment builder.
                </p>
              ) : (
                <>
                  <p className="text-sm text-[var(--text-secondary)]">
                    {data.defence.median_score === null
                      ? `Asked of ${data.defence.asked}, none graded yet.`
                      : `Median ${Math.round(data.defence.median_score)} over ${
                          data.defence.graded
                        } graded, of ${data.defence.asked} asked.`}
                  </p>
                  <ul className="mt-3 space-y-1.5">
                    {Object.entries(data.defence.statuses).map(([status, count]) => (
                      <li
                        key={status}
                        className="flex items-baseline justify-between gap-3 border-b border-[var(--border)] pb-1.5 text-sm"
                      >
                        <span className="text-[var(--text-secondary)]">
                          {DEFENCE_STATUS_LABELS[status] ?? status.replace(/_/g, " ")}
                        </span>
                        <span className="tabular font-medium text-[var(--text)]">{count}</span>
                      </li>
                    ))}
                  </ul>
                  {data.defence.off_code > 0 && (
                    <p
                      className={cn("mt-3 text-xs leading-relaxed text-[var(--warning)]")}
                      data-testid="insights-off-code"
                    >
                      {data.defence.off_code} explanation
                      {data.defence.off_code === 1 ? "" : "s"} did not match the code that was
                      submitted. Worth reading the transcript — it is a prompt, not a verdict.
                    </p>
                  )}
                </>
              )}
            </Card>
          </div>

          {/* Who did what. Lives here rather than on its own page because
              the question it answers -- "why does this number look like
              that" -- is the question somebody is already asking when they
              open this screen. */}
          <Card className="px-5 py-4">
            <AuditLog />
          </Card>

          {/* Said once, plainly, rather than left as a hole somebody has to
              notice. Assistant usage is the one signal that cannot be read
              in bulk: the interaction rows carry no org id, so an org-wide
              figure costs one query per attempt. */}
          <p className="text-xs leading-relaxed text-[var(--text-muted)]">
            Assistant use and code attribution are per candidate, on the Candidates panel.
          </p>
        </div>
      )}
    </AppShell>
  );
}
