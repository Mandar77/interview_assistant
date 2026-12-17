/**
 * RecruiterPanel — candidate decision panel.
 * Location: frontend/src/pages/employer/RecruiterPanel.tsx
 *
 * A scannable candidate table (score + proctoring flags), with a side drawer
 * for per-question scoring, the proctoring timeline, and verdict actions.
 */

import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowDown,
  ArrowUp,
  Bot,
  CheckCircle2,
  ClipboardList,
  Copy,
  EyeOff,
  BarChart3,
  MessageSquare,
  ShieldAlert,
  ShieldQuestion,
  Users,
} from "lucide-react";
import {
  assessmentApi,
  recruiterApi,
  type AiUsage,
  type Assessment,
  type DefenceSummary,
  type SubmissionMatch,
  type CandidatePanelRow,
  type CohortStanding,
  type IntegrityAssessment,
  type ReviewSummary,
  type StoredReview,
} from "../../api/platform";
import AppShell from "../../ui/AppShell";
import { Button, EmptyState, Select, Skeleton, Textarea } from "../../ui";
import { useSkeletonHandoff } from "../../ui/useSkeletonHandoff";
import RecordingPlayer from "../../components/RecordingPlayer";
import AnswerFileLink from "../../components/AnswerFileLink";
import { EMPLOYER_NAV } from "./nav";
import { cn, formatScore, getScoreColor } from "../../lib/utils";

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

// Attempt scores are the percentage of available points earned, 0-100.
const scoreColor = getScoreColor;

/** Tone per integrity level. "none" is green only when something was watched. */
/** The permissions behind each signal, named for a person. */
const PERMISSION_LABELS: Record<string, string> = {
  require_camera: "camera",
  require_mic: "microphone",
  require_screen_share: "screen sharing",
  force_fullscreen: "fullscreen",
  block_copy_paste: "copy/paste blocking",
  block_tab_switch: "tab-switch blocking",
};

const permissionLabel = (key: string) => PERMISSION_LABELS[key] ?? key.replace(/_/g, " ");

const LEVEL_TONE: Record<string, string> = {
  none: "text-[var(--success)]",
  low: "text-[var(--text-secondary)]",
  medium: "text-[var(--warning)]",
  high: "text-[var(--error)]",
};

const LEVEL_LABEL: Record<string, string> = {
  none: "Clean",
  low: "Low",
  medium: "Medium",
  high: "High",
};

/**
 * The AI-use column.
 *
 * A different question from integrity. Not "was anything suspicious" --
 * using an assistant is permitted where the assessment allows it -- but
 * "how much of this did they write".
 *
 * Three states, deliberately not collapsed into one percentage. An
 * assessment that never offered an assistant has no record, and rendering
 * that as 0% would claim the candidate wrote everything unaided on evidence
 * nobody collected. That is the mistake the integrity column used to make
 * with "Clean", and it is not worth making twice.
 */
function AiUsageCell({ usage }: { usage?: AiUsage }) {
  if (!usage || !usage.available) {
    return <span className="text-[var(--text-muted)]">—</span>;
  }
  if (!usage.used) {
    // Offered and declined. That is a finding, and a different one from
    // "we were not looking".
    return <span className="text-[var(--text-secondary)]">Not used</span>;
  }

  const share = usage.overall_agent_share;
  return (
    <span className="inline-flex items-center gap-1.5">
      <Bot size={14} className="text-[var(--text-muted)]" aria-hidden />
      <span className={usage.notable ? "text-[var(--warning)]" : "text-[var(--text-secondary)]"}>
        {share === null ? `${usage.total_turns} turns` : `${Math.round(share * 100)}% agent`}
      </span>
    </span>
  );
}

/**
 * The "matches" column.
 *
 * Three states, and the first two are easy to confuse to a candidate's
 * cost:
 *
 *   not compared  -- the panel is showing several assessments at once, so
 *                    there is no cohort. Comparing an answer to one problem
 *                    against an answer to another says nothing.
 *   compared, none -- everybody was compared and nothing turned up.
 *   matched        -- here is who, and how much.
 *
 * A dash for the first would read as the second, which is a clean bill of
 * health nobody earned.
 */
function MatchCell({
  match,
  compared,
}: {
  match?: SubmissionMatch | null;
  compared?: boolean;
}) {
  if (!compared) {
    return (
      <span className="text-[var(--text-muted)]" title="Pick one assessment to compare submissions">
        —
      </span>
    );
  }
  if (!match) {
    return <span className="text-[var(--text-secondary)]">No match</span>;
  }
  return (
    <span className="inline-flex items-center gap-1.5">
      <Copy size={14} className="text-[var(--text-muted)]" aria-hidden />
      <span
        className={
          match.notable ? "text-[var(--warning)]" : "text-[var(--text-secondary)]"
        }
      >
        {Math.round(match.similarity * 100)}%
        {match.assistant_explains ? " (assistant)" : ""}
      </span>
    </span>
  );
}

/**
 * The defence column.
 *
 * The one that turns the AI-use column beside it from a statistic into a
 * judgement. "62% agent" says how much of the code came from an assistant;
 * it says nothing about whether the person who submitted it understood a
 * line of it. This says that.
 *
 * Five states, and collapsing any pair of them would mislead a reviewer who
 * is deciding about a person:
 *
 *   not required  -- the assessment never asked. Nothing to report.
 *   not applicable -- it asked, but there was no substantial code to ask about.
 *   pending       -- asked, and they have not finished. Not a refusal.
 *   skipped       -- asked, and they declined. A finding.
 *   a score       -- they answered.
 *
 * Two numbers, not one. The first is how well they explained it; the second
 * is whether the explanation described the code they actually submitted. A
 * high first and a low second is the specific pattern worth looking at --
 * a fluent, sensible account of something that is not what is on the page.
 */
function DefenceCell({ defence }: { defence?: DefenceSummary }) {
  if (!defence || !defence.required) {
    return (
      <span className="text-[var(--text-muted)]" title="This assessment did not ask for a defence">
        —
      </span>
    );
  }
  if (defence.status === "not_applicable") {
    return <span className="text-[var(--text-muted)]">Nothing to defend</span>;
  }
  if (defence.status === "pending") {
    return <span className="text-[var(--text-muted)]">Not done</span>;
  }
  if (defence.status === "skipped") {
    return <span className="text-[var(--warning)]">Skipped</span>;
  }
  if (defence.defence_score === null) {
    return <span className="text-[var(--text-muted)]">Not graded</span>;
  }
  return (
    <span className="inline-flex items-center gap-1.5">
      <MessageSquare size={14} className="text-[var(--text-muted)]" aria-hidden />
      <span className={cn("font-mono", scoreColor(defence.defence_score))}>
        {Math.round(defence.defence_score)}
      </span>
      {defence.grounding_concern && (
        <span className="text-xs text-[var(--warning)]" title="The explanation did not match the submitted code">
          off-code
        </span>
      )}
    </span>
  );
}

/**
 * Where this score sits among everyone else's.
 *
 * A raw score is a measurement without a unit: "72" is the best submission an
 * employer has had or the worst, depending entirely on an assessment's own
 * scale, and the Score column renders both identically.
 *
 * The denominator is always on screen. "68th percentile" invites a reader to
 * imagine a cohort of hundreds; "68th of 9" does not, and the second is what
 * the panel actually knows. Below MEANINGFUL_COHORT the backend marks the
 * standing thin and the cell says the number is worth little -- which is a
 * more useful thing to show than either a confident percentile or a dash.
 */
/**
 * How many people have reviewed this, and whether they agree.
 *
 * `single` is its own state and reads as "1 review", never as agreement:
 * one person concurring with nobody is not a consensus, and a panel that
 * rendered it as one would tell a reader the opposite of the truth.
 *
 * Nothing here is averaged. "2 advance, 1 reject" is what a reviewer needs;
 * a mean of three verdicts is at its most confident exactly when the
 * disagreement is worst.
 */
const AGREEMENT_LABELS: Record<string, { text: string; tone: string }> = {
  unanimous: { text: "agreed", tone: "var(--success)" },
  leaning: { text: "agreed, next step differs", tone: "var(--text-muted)" },
  split: { text: "split", tone: "var(--warning)" },
};

function ReviewCell({ review }: { review?: ReviewSummary }) {
  if (!review || review.count === 0) {
    return (
      <span className="text-[var(--text-muted)]" title="Nobody has filed a review yet">
        —
      </span>
    );
  }
  const agreement = AGREEMENT_LABELS[review.agreement];
  return (
    <span className="inline-flex items-center gap-1.5" data-testid="review-cell">
      <ClipboardList size={14} className="text-[var(--text-muted)]" aria-hidden />
      <span className="tabular font-medium text-[var(--text)]">{review.count}</span>
      <span
        className="text-xs"
        style={{ color: agreement ? agreement.tone : "var(--text-muted)" }}
      >
        {/* A lone review says so rather than borrowing a consensus word. */}
        {agreement ? agreement.text : "1 review"}
      </span>
    </span>
  );
}

/**
 * The scorecard, and everybody else's once yours is in.
 *
 * The withholding is the point. Reading somebody's "strong hire" before you
 * write yours moves what you write, reliably, and nobody who does it notices
 * that it did -- which is exactly why asking reviewers not to look does not
 * work and the endpoint simply does not serve it. Until you file, you are
 * told how many others exist and nothing else, because "nobody has looked at
 * this" and "two people have and you cannot see them yet" are different
 * things to be told.
 *
 * Four points and no middle: an even scale has no "fine either way", which
 * is the rating people reach for when they have not decided.
 */
function Scorecard({
  attemptId,
  review,
  onFiled,
}: {
  attemptId: string;
  review: {
    mine: StoredReview | null;
    others: StoredReview[];
    others_count: number;
    withheld: boolean;
    summary: ReviewSummary | null;
    criteria: string[];
    rating_labels: Record<string, string>;
  };
  onFiled: () => void;
}) {
  const [ratings, setRatings] = useState<Record<string, number>>(
    () => review.mine?.ratings ?? {},
  );
  const [note, setNote] = useState(review.mine?.note ?? "");
  const [verdict, setVerdict] = useState(review.mine?.verdict ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const file = async () => {
    setSaving(true);
    setError("");
    try {
      await recruiterApi.review(attemptId, verdict, ratings, note.trim() || undefined);
      onFiled();
    } catch {
      setError("Could not file your review.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3"
      data-testid="scorecard"
    >
      <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
        {review.mine ? "Your review" : "Your review — not yet filed"}
      </p>

      <div className="mt-3 space-y-2.5">
        {review.criteria.map((name) => (
          <div key={name}>
            <p className="mb-1 text-sm text-[var(--text-secondary)]">{name}</p>
            <div className="flex gap-1.5" role="group" aria-label={name}>
              {[1, 2, 3, 4].map((value) => {
                const picked = ratings[name] === value;
                return (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={picked}
                    onClick={() =>
                      setRatings((prev) => {
                        // Clicking the chosen point again clears it. An
                        // unrated criterion is a real answer -- "I did not
                        // see enough to say" -- and a scorecard that cannot
                        // express it collects guesses instead.
                        const next = { ...prev };
                        if (picked) delete next[name];
                        else next[name] = value;
                        return next;
                      })
                    }
                    className={cn(
                      "flex-1 rounded-[var(--radius-control)] border px-2 py-1.5 text-xs transition-[background-color,border-color,color]",
                      picked
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)]"
                        : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-muted)] hover:border-[var(--border-strong)]",
                    )}
                  >
                    {review.rating_labels[String(value)] ?? value}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      <div className="mt-3">
        <p className="mb-1 text-sm text-[var(--text-secondary)]">Your verdict</p>
        <div className="flex gap-1.5" role="group" aria-label="Your verdict">
          {[
            ["advance", "Advance"],
            ["schedule_live", "Schedule"],
            ["reject", "Reject"],
          ].map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={verdict === value}
              onClick={() => setVerdict(value)}
              className={cn(
                "flex-1 rounded-[var(--radius-control)] border px-2 py-1.5 text-xs transition-[background-color,border-color,color]",
                verdict === value
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-muted)] hover:border-[var(--border-strong)]",
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <Textarea
        rows={2}
        className="mt-3 text-sm"
        placeholder="What you saw, in your own words…"
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />

      {error && <p className="mt-2 text-xs text-[var(--error)]" role="alert">{error}</p>}

      {/* The disabled state is the enforcement, not a second guard inside
          `file`. A check there would be unreachable from the DOM -- browsers
          do not fire click on a disabled button -- and an unreachable
          defence is one no test can tell you has gone. */}
      <Button size="sm" className="mt-3 w-full" onClick={file} loading={saving} disabled={!verdict}>
        {review.mine ? "Update your review" : "File your review"}
      </Button>

      {/* What is being withheld, and why. A blank space here would read as
          "nobody else has looked", which is a different and wrong thing. */}
      {review.withheld && (
        <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]" data-testid="withheld">
          {review.others_count} other review{review.others_count === 1 ? "" : "s"} on
          file. You will see {review.others_count === 1 ? "it" : "them"} once you have
          filed your own — reading someone else's first changes what you write.
        </p>
      )}

      {review.others.length > 0 && (
        <div className="mt-4 border-t border-[var(--border)] pt-3" data-testid="other-reviews">
          <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
            Other reviewers
          </p>
          {review.summary && (
            <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
              {Object.entries(review.summary.verdicts)
                .map(([v, n]) => `${n} ${v.replace("_", " ")}`)
                .join(" · ")}
              {review.summary.agreement === "split" && (
                <span className="text-[var(--warning)]"> — split</span>
              )}
            </p>
          )}
          {review.others.map((other) => (
            <div key={other.reviewer_id} className="mt-2.5">
              <p className="text-sm text-[var(--text)]">
                {other.reviewer_username}
                <span className="ml-2 text-xs capitalize text-[var(--text-muted)]">
                  {other.verdict.replace("_", " ")}
                </span>
              </p>
              {other.note && (
                <p className="mt-0.5 whitespace-pre-wrap text-sm leading-relaxed text-[var(--text-secondary)]">
                  {other.note}
                </p>
              )}
            </div>
          ))}

          {/* The spread, never a mean. A 1 and a 4 average to the same 2.5
              as two 2s and a 3, and those are opposite situations. */}
          {review.summary?.criteria
            .filter((c) => c.ratings.length > 0)
            .map((c) => (
              <p key={c.name} className="mt-1.5 text-xs text-[var(--text-muted)]">
                {c.name}: {c.ratings.join(", ")}
                {c.unrated > 0 && ` · ${c.unrated} did not rate it`}
                {c.disputed && (
                  <span className="text-[var(--warning)]"> · reviewers disagree</span>
                )}
              </p>
            ))}
        </div>
      )}
    </div>
  );
}

type ScoreBucket = NonNullable<CohortStanding["distribution"]>[number];

function StandingCell({ standing }: { standing?: CohortStanding }) {
  if (!standing?.compared) {
    return (
      <span
        className="text-[var(--text-muted)]"
        title="Nobody to compare against. Pick one assessment above to rank its candidates."
      >
        —
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5" data-testid="standing-cell">
      <span className="tabular font-medium text-[var(--text)]">
        {standing.rank}
        <span className="text-[var(--text-muted)]"> of {standing.cohort_size}</span>
      </span>
      {standing.thin ? (
        <span
          className="text-xs text-[var(--text-muted)]"
          title={`Only ${standing.cohort_size} scored submissions so far — a percentile over this few people says very little.`}
        >
          too few to rank
        </span>
      ) : (
        <span className="text-xs text-[var(--text-muted)]">
          {Math.round(standing.percentile ?? 0)}th pct
        </span>
      )}
    </span>
  );
}

/**
 * The integrity column.
 *
 * It used to print the sum of every proctoring event -- "6 flags" -- which
 * weighted a blocked copy the same as a second face on camera, and showed
 * "Clean" for candidates nobody was watching. Both readings sent recruiters
 * to the wrong conclusion, in opposite directions.
 */
function IntegrityCell({
  integrity,
  rawFlags,
}: {
  integrity?: IntegrityAssessment;
  rawFlags: number;
}) {
  // Attempts recorded before the weighted read existed still have counts.
  if (!integrity) {
    return rawFlags === 0 ? (
      <span className="inline-flex items-center gap-1.5 text-[var(--text-muted)]">
        <CheckCircle2 size={14} /> No events
      </span>
    ) : (
      <span className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
        <ShieldAlert size={14} /> {rawFlags} event{rawFlags > 1 ? "s" : ""}
      </span>
    );
  }

  // Nothing was being watched. Saying "Clean" here would claim evidence we
  // never collected -- the single most misleading thing this cell could do.
  if (!integrity.assessed) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[var(--text-muted)]">
        <ShieldQuestion size={14} /> Not monitored
      </span>
    );
  }

  const tone = LEVEL_TONE[integrity.level] ?? "text-[var(--text-secondary)]";
  return (
    <span className={cn("inline-flex items-center gap-1.5", tone)}>
      {integrity.level === "none" ? <CheckCircle2 size={14} /> : <ShieldAlert size={14} />}
      {LEVEL_LABEL[integrity.level] ?? integrity.level}
      {integrity.level !== "none" && (
        <span className="tabular text-xs text-[var(--text-muted)]">
          {Math.round(integrity.score)}
        </span>
      )}
    </span>
  );
}

/* ─────────────────────────── Sorting ─────────────────────────── */

/**
 * The one rule every sort key here obeys: **unmeasured is not zero.**
 *
 * Each of these columns has a state meaning "nobody looked" -- an assessment
 * with no proctoring, an attempt nobody compared, a defence nobody asked
 * for. The cells already refuse to render those as a number, because a dash
 * that reads as 0% is a claim about a candidate made on evidence nobody
 * collected. Sorting can make exactly the same mistake more quietly: sort
 * ascending by AI use with `null` coerced to 0 and every unmonitored
 * candidate rises to the top of a list the recruiter is reading as
 * "cleanest first".
 *
 * So a key is `null` when the signal was not collected, and nulls sink to
 * the bottom in BOTH directions. They are not the best and not the worst --
 * they are not on the scale.
 */
type SortKey =
  | "candidate"
  | "score"
  | "integrity"
  | "ai"
  | "matches"
  | "defence"
  | "standing"
  | "reviews"
  | "submitted";

const INTEGRITY_RANK: Record<string, number> = { none: 0, low: 1, medium: 2, high: 3 };

function sortValue(row: CandidatePanelRow, key: SortKey): number | string | null {
  switch (key) {
    case "candidate":
      return row.candidate_username ?? "";
    case "score":
      return row.overall_score ?? null;
    case "integrity":
      // Not monitored is not clean. It is the state the old panel rendered
      // as "Clean" and sent recruiters to the wrong conclusion.
      return row.integrity?.assessed ? INTEGRITY_RANK[row.integrity.level] ?? null : null;
    case "ai": {
      const usage = row.ai_usage;
      if (!usage?.available) return null;        // never offered
      if (!usage.used) return 0;                 // offered and declined: a real zero
      // Used, but the share could not be computed. Known-to-have-used with
      // an unknown amount is genuinely unmeasured on this scale, so it
      // sinks rather than being guessed at either end.
      return usage.overall_agent_share ?? null;
    }
    case "matches":
      if (!row.compared) return null;            // no cohort to compare within
      return row.similarity ? row.similarity.similarity : 0;
    case "defence": {
      const d = row.defence;
      if (!d?.required || d.status !== "completed") return null;
      return d.defence_score;
    }
    case "reviews": {
      const r = row.review;
      // Unreviewed is unmeasured, not "least contentious". A split outranks
      // agreement because the reason to sort this column is to find the
      // candidates somebody needs to settle an argument about.
      if (!r || r.count === 0) return null;
      return r.agreement === "split" ? 1000 + r.count : r.count;
    }
    case "standing":
      // Not compared is not "worst". It is the column with no cohort behind
      // it, and a row that sorts to the bottom would read as a bad result.
      return row.benchmark?.compared ? row.benchmark.percentile : null;
    case "submitted":
      return row.submitted_at ? Date.parse(row.submitted_at) : null;
  }
}

function sortRows(rows: CandidatePanelRow[], key: SortKey, desc: boolean) {
  // Copied, not sorted in place: the fetched array is state, and mutating
  // it means React cannot tell the order changed.
  return [...rows].sort((a, b) => {
    const left = sortValue(a, key);
    const right = sortValue(b, key);
    if (left === null && right === null) return 0;
    if (left === null) return 1;                 // nulls last, both directions
    if (right === null) return -1;
    const cmp =
      typeof left === "string" && typeof right === "string"
        ? left.localeCompare(right)
        : (left as number) - (right as number);
    return desc ? -cmp : cmp;
  });
}

/** A column header that sorts. Announces its state to a screen reader. */
function SortableHeader({
  label,
  column,
  active,
  desc,
  onSort,
  className = "",
}: {
  label: string;
  column: SortKey;
  active: boolean;
  desc: boolean;
  onSort: (column: SortKey) => void;
  className?: string;
}) {
  return (
    <th
      className={cn("px-5 py-3 font-medium", className)}
      aria-sort={active ? (desc ? "descending" : "ascending") : "none"}
    >
      <button
        onClick={() => onSort(column)}
        className="inline-flex items-center gap-1 uppercase tracking-wide hover:text-[var(--text)]"
      >
        {label}
        {active &&
          (desc ? <ArrowDown size={12} aria-hidden /> : <ArrowUp size={12} aria-hidden />)}
      </button>
    </th>
  );
}

export default function RecruiterPanel() {
  const navigate = useNavigate();
  const [rows, setRows] = useState<CandidatePanelRow[]>([]);
  const [assessments, setAssessments] = useState<Assessment[]>([]);
  const [loading, setLoading] = useState(true);
  const handoff = useSkeletonHandoff(loading);
  const [detail, setDetail] = useState<any | null>(null);
  const [working, setWorking] = useState(false);

  /** Which assessment the panel is scoped to. "" is every assessment. */
  const [assessmentId, setAssessmentId] = useState("");
  const [autoScoped, setAutoScoped] = useState(false);

  const [sortKey, setSortKey] = useState<SortKey>("submitted");
  // Newest first. A review queue is read from the top, and the server
  // returns these oldest-first.
  const [sortDesc, setSortDesc] = useState(true);

  const load = (scope = assessmentId) => {
    setLoading(true);
    recruiterApi
      .candidates(scope || undefined)
      .then(setRows)
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load(assessmentId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assessmentId]);

  // The assessment list is only needed for the selector, so a failure to
  // load it costs the filter and not the panel.
  useEffect(() => {
    assessmentApi.list().then(setAssessments).catch(() => {});
  }, []);

  /**
   * Scope to the only assessment in play, once.
   *
   * Cross-submission similarity is computed per assessment -- comparing an
   * answer to one problem against an answer to another says nothing -- so an
   * unscoped panel has no cohort and the Matches column is switched off. When
   * every row already belongs to one assessment, "All" and that assessment
   * are the same view, and leaving the column off is a feature withheld for
   * no reason. For a while this was the whole product: the column shipped,
   * the panel never passed an assessment id, and there was no selector, so
   * it rendered a dash for everybody forever.
   *
   * Once only, and never over a choice the recruiter has made.
   */
  useEffect(() => {
    if (autoScoped || assessmentId || loading) return;
    const distinct = [...new Set(rows.map((r) => r.assessment_id).filter(Boolean))];
    if (distinct.length === 1) {
      setAutoScoped(true);
      setAssessmentId(distinct[0]);
    }
  }, [rows, assessmentId, autoScoped, loading]);

  const sorted = useMemo(() => sortRows(rows, sortKey, sortDesc), [rows, sortKey, sortDesc]);

  const onSort = (column: SortKey) => {
    if (column === sortKey) return setSortDesc((d) => !d);
    setSortKey(column);
    // Names read naturally A-Z; every other column is most-interesting-first.
    setSortDesc(column !== "candidate");
  };

  const openDetail = async (attemptId: string) => setDetail(await recruiterApi.candidateDetail(attemptId));

  const decide = async (attemptId: string, verdict: string) => {
    setWorking(true);
    try {
      await recruiterApi.decision(attemptId, verdict, undefined, verdict !== "schedule_live");
      if (verdict === "schedule_live") return navigate("/employer/scheduler", { state: { attemptId } });
      setDetail(null);
      load();  // same scope: a verdict must not silently widen the view
    } finally {
      setWorking(false);
    }
  };

  return (
    <AppShell nav={EMPLOYER_NAV} title="Recruiter Panel">
      <h1 className="mb-1 text-2xl font-semibold tracking-tight text-[var(--text)]">Candidates</h1>
      <p className="mb-4 text-sm text-[var(--text-muted)]">
        Review submitted attempts, inspect proctoring flags, and make a decision.
      </p>

      {/* Scoping to one assessment is not only a filter.
          Submissions can only be compared against each other within one
          assessment, so this control is what switches the Matches column on.
          It says so, rather than leaving a recruiter to discover that a
          column of dashes was a setting and not a result. */}
      <div className="mb-6 flex flex-wrap items-center gap-3">
        <label
          htmlFor="assessment-filter"
          className="text-xs uppercase tracking-wide text-[var(--text-muted)]"
        >
          Assessment
        </label>
        <Select
          id="assessment-filter"
          className="w-auto min-w-56"
          value={assessmentId}
          onChange={(e) => {
            // A deliberate choice, so stop trying to pick one for them.
            setAutoScoped(true);
            setAssessmentId(e.target.value);
          }}
        >
          <option value="">All assessments</option>
          {assessments.map((a) => (
            <option key={a.id} value={a.id}>
              {a.title}
            </option>
          ))}
        </Select>
        {!assessmentId && (
          <span className="text-xs text-[var(--text-muted)]">
            Pick one to compare submissions against each other.
          </span>
        )}
      </div>

      {/* Said once, above the table, rather than repeated per row. A
          reviewer needs to know the rule, not be reminded of it fifty
          times. */}
      {!loading && sorted.some((r) => r.blinded) && (
        <p
          className="mb-3 flex items-start gap-2 text-sm text-[var(--text-muted)]"
          data-testid="blind-notice"
        >
          <EyeOff size={14} className="mt-0.5 shrink-0" aria-hidden />
          Names are hidden on this assessment until you file your own review of
          a candidate. Judge the work first — a name carries a gender, an
          ethnicity and a university, and all three move how the same
          submission reads.
        </p>
      )}

      {handoff.pending ? (
        handoff.placeholder && (
          <div className="space-y-2">
            {[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full" />)}
          </div>
        )
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<Users size={22} />}
          title={assessmentId ? "No submissions for this assessment" : "No submissions yet"}
          description={
            // An empty panel because of a filter and an empty panel because
            // nobody has finished anything are different situations, and the
            // first one has an action attached to it.
            assessmentId
              ? "Nobody has completed this one yet. Choose another assessment, or All, above."
              : "When candidates complete an assigned assessment, they'll appear here for review."
          }
        />
      ) : (
        <div className="overflow-hidden rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-sm)]">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-[var(--border)] text-left text-xs uppercase tracking-wide text-[var(--text-muted)]">
                {(
                  [
                    ["Candidate", "candidate"],
                    ["Score", "score"],
                    ["Integrity", "integrity"],
                    ["AI use", "ai"],
                    ["Matches", "matches"],
                    ["Defence", "defence"],
                    ["Standing", "standing"],
                    ["Reviews", "reviews"],
                    ["Submitted", "submitted"],
                  ] as [string, SortKey][]
                ).map(([label, column]) => (
                  <SortableHeader
                    key={column}
                    label={label}
                    column={column}
                    active={sortKey === column}
                    desc={sortDesc}
                    onSort={onSort}
                  />
                ))}
                {/* Not sortable: a verdict is a handful of categories with
                    no order between them, and sorting by it would only ever
                    be a crude filter for "pending". */}
                <th className="px-5 py-3 font-medium">Verdict</th>
                <th className="px-5 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {sorted.map((r) => {
                const flags = Object.values(r.proctoring_summary || {}).reduce((a, b) => a + b, 0);
                return (
                  <tr key={r.attempt_id} className="transition-colors hover:bg-[var(--surface-2)]">
                    <td className="px-5 py-3.5 font-medium text-[var(--text)]">
                      <span className="inline-flex items-center gap-1.5">
                        {r.candidate_username}
                        {/* A pseudonym with no explanation reads as a bug,
                            or worse as a candidate who declined to give
                            their name. */}
                        {r.blinded && (
                          <EyeOff
                            size={13}
                            className="text-[var(--text-muted)]"
                            aria-label="Name hidden until you file your review"
                          />
                        )}
                      </span>
                    </td>
                    <td className={cn("px-5 py-3.5 font-mono font-semibold", scoreColor(r.overall_score))}>
                      {formatScore(r.overall_score)}<span className="text-[var(--text-muted)]">/100</span>
                    </td>
                    <td className="px-5 py-3.5">
                      <IntegrityCell integrity={r.integrity} rawFlags={flags} />
                    </td>
                    <td className="px-5 py-3.5">
                      <AiUsageCell usage={r.ai_usage} />
                    </td>
                    <td className="px-5 py-3.5">
                      <MatchCell match={r.similarity} compared={r.compared} />
                    </td>
                    <td className="px-5 py-3.5">
                      <DefenceCell defence={r.defence} />
                    </td>
                    <td className="px-5 py-3.5">
                      <StandingCell standing={r.benchmark} />
                    </td>
                    <td className="px-5 py-3.5">
                      <ReviewCell review={r.review} />
                    </td>
                    <td className="px-5 py-3.5 text-[var(--text-secondary)]">
                      {r.submitted_at ? new Date(r.submitted_at).toLocaleDateString() : "—"}
                    </td>
                    <td className="px-5 py-3.5 capitalize text-[var(--text-secondary)]">
                      {r.verdict?.replace("_", " ")}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <Button variant="ghost" size="sm" onClick={() => openDetail(r.attempt_id)}>
                        Review
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Detail drawer */}
      {detail && (
        <div className="fixed inset-0 z-50 flex justify-end" style={{ background: "var(--overlay)" }} onClick={() => setDetail(null)}>
          <div
            className="h-full w-full max-w-md animate-rise-in overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-lg)]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-4 flex items-start justify-between">
              <div>
                <h2 className="text-lg font-semibold text-[var(--text)]">
                  <span className="inline-flex items-center gap-2">
                    {detail.attempt.candidate_username}
                    {detail.blinded && (
                      <EyeOff
                        size={15}
                        className="text-[var(--text-muted)]"
                        aria-label="Name hidden until you file your review"
                      />
                    )}
                  </span>
                </h2>
                <p
                  className="text-sm text-[var(--text-muted)]"
                  data-testid="drawer-assessment"
                >
                  {detail.assessment_title}
                </p>
              </div>
              <button onClick={() => setDetail(null)} className="rounded-[var(--radius-control)] p-1 text-[var(--text-muted)] hover:bg-[var(--surface-3)] hover:text-[var(--text)]">
                ✕
              </button>
            </div>

            <div className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
              <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">Overall score</p>
              <p className={cn("mt-0.5 font-mono text-3xl font-semibold", scoreColor(detail.attempt.overall_score))}>
                {formatScore(detail.attempt.overall_score)}<span className="text-lg text-[var(--text-muted)]">/100</span>
              </p>
            </div>

            {/* The standing, immediately under the score it qualifies.
                A percentile on its own is a number a reviewer has to take on
                faith, so the distribution comes with it: the question they
                are actually asking -- "is 72 good here?" -- is answered by
                the shape, and only then by the percentile. */}
            {detail.benchmark?.compared && (
              <div
                className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3"
                data-testid="drawer-standing"
              >
                <div className="flex items-baseline justify-between gap-3">
                  <p className="flex items-center gap-1.5 text-xs uppercase tracking-wide text-[var(--text-muted)]">
                    <BarChart3 size={12} aria-hidden /> Standing
                  </p>
                  <p className="tabular text-sm font-medium text-[var(--text)]">
                    {detail.benchmark.rank}
                    <span className="text-[var(--text-muted)]"> of {detail.benchmark.cohort_size}</span>
                  </p>
                </div>

                <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
                  {detail.benchmark.thin ? (
                    <>
                      Only {detail.benchmark.cohort_size} scored submissions so far. A
                      percentile over this few people says very little — the rank above is
                      the honest version of it.
                    </>
                  ) : (
                    <>
                      Ahead of about {Math.round(detail.benchmark.percentile ?? 0)}% of the{" "}
                      {detail.benchmark.cohort_size} people scored on this assessment.
                      {detail.benchmark.median !== null && (
                        <> The middle score is {Math.round(detail.benchmark.median)}.</>
                      )}
                    </>
                  )}
                </p>

                {(detail.benchmark.distribution ?? []).length > 0 && (
                  <>
                    <div
                      className="mt-3 flex h-14 items-end gap-0.5"
                      role="img"
                      aria-label={`Score distribution across ${detail.benchmark.cohort_size} submissions`}
                    >
                      {detail.benchmark.distribution!.map((b: ScoreBucket) => {
                        const tallest = Math.max(
                          ...detail.benchmark!.distribution!.map((x: ScoreBucket) => x.count),
                          1,
                        );
                        const score = detail.attempt.overall_score;
                        // The bucket this candidate is in. The top of the
                        // range belongs to the last bucket, matching how the
                        // backend assigns a perfect score.
                        const mine =
                          typeof score === "number" &&
                          score >= b.from &&
                          (score < b.to || b.to >= 100);
                        return (
                          <div
                            key={b.from}
                            data-testid="score-bucket"
                            // The bar that answers "where am I". Marked so a
                            // test can assert it rather than inferring the
                            // highlight from an inline colour.
                            data-current={mine ? "true" : "false"}
                            title={`${b.from}–${b.to}: ${b.count}`}
                            className="flex-1 rounded-t-[2px]"
                            style={{
                              // A zero-count bucket keeps a hairline, so the
                              // gaps in a distribution read as empty rather
                              // than as the chart having stopped.
                              height: `${Math.max(3, (b.count / tallest) * 100)}%`,
                              background: mine ? "var(--accent)" : "var(--surface-3)",
                            }}
                          />
                        );
                      })}
                    </div>
                    <div className="mt-1 flex justify-between text-2xs text-[var(--text-muted)]">
                      <span>0</span>
                      <span>100</span>
                    </div>
                  </>
                )}
              </div>
            )}

            <h3 className="mb-2 text-sm font-semibold text-[var(--text-secondary)]">Per-question</h3>
            <ul className="mb-5 space-y-1">
              {(detail.attempt.scoring?.per_question ?? []).map((pq: any, i: number) => (
                <li key={i} className="border-b border-[var(--border)] py-1.5 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-[var(--text-secondary)]">{pq.type} · {pq.scoring_mode}</span>
                    <span className="font-mono font-medium text-[var(--text)]">{pq.score}/{pq.max_score}</span>
                  </div>
                  {/* Spoken answers can be heard, not just read. The transcript
                      is what the score was built from; the audio is what says
                      whether they actually said it. */}
                  {pq.type === "video_answer" && pq.question_id && (
                    <RecordingPlayer
                      attemptId={detail.attempt.id}
                      questionId={pq.question_id}
                    />
                  )}
                  {/* A file-upload answer is scored by a person, so the one
                      thing this panel owes them is the file. */}
                  {pq.type === "file_upload" && pq.question_id && (
                    <AnswerFileLink
                      attemptId={detail.attempt.id}
                      questionId={pq.question_id}
                    />
                  )}
                </li>
              ))}
            </ul>

            {/* Integrity, with the evidence that produced it.
                A level shown on its own gets read as a verdict. Each
                contribution carries its own innocent explanation for the
                same reason: a reviewer who only ever sees the damning
                reading stops treating the flag as a prompt. */}
            {detail.integrity && (
              <div className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
                <div className="flex items-baseline justify-between">
                  <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">Integrity</p>
                  <IntegrityCell integrity={detail.integrity} rawFlags={0} />
                </div>

                {!detail.integrity.assessed ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    This assessment had no proctoring enabled, so there is nothing to report.
                    That is not the same as a clean result.
                  </p>
                ) : detail.integrity.contributions.length === 0 ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    No integrity signals were recorded during this attempt.
                  </p>
                ) : (
                  <ul className="mt-2.5 space-y-2">
                    {detail.integrity.contributions.map((c: any) => (
                      <li key={c.type}>
                        <div className="flex items-baseline justify-between gap-3 text-sm">
                          <span className="text-[var(--text)]">{c.description}</span>
                          <span className="tabular shrink-0 text-xs text-[var(--text-muted)]">
                            +{Math.round(c.points)}
                          </span>
                        </div>
                        <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">{c.caveat}</p>
                      </li>
                    ))}
                  </ul>
                )}

                {detail.integrity.assessed && detail.integrity.not_monitored?.length > 0 && (
                  <p className="mt-3 text-xs text-[var(--text-muted)]">
                    Not covered: {detail.integrity.not_monitored.map(permissionLabel).join(", ")}.
                  </p>
                )}

                {/* Asked for and captured anyway nothing. Without this line a
                    reviewer reads the "Not covered" list above and infers
                    that whatever is missing from it WAS covered -- which is
                    how a screen-share-only assessment used to read as a
                    clean, monitored result. */}
                {(detail.integrity.unrecorded?.length ?? 0) > 0 && (
                  <p
                    className="mt-2 text-xs leading-relaxed text-[var(--warning)]"
                    data-testid="integrity-unrecorded"
                  >
                    This assessment asks for{" "}
                    {detail.integrity.unrecorded!.map(permissionLabel).join(", ")}, but nothing
                    is recorded from it and no signal reaches this panel. Treat it as not
                    covered.
                  </p>
                )}

                <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                  A flag is a reason to look, not a finding. Every signal here has an innocent
                  explanation, and none of this affects the score.
                </p>
              </div>
            )}

            {/* Could they account for what they submitted?
                The measurement the rest of this drawer exists to be read
                against. Every answer is printed in full under its score,
                because "48/100 for explaining their own code" with nothing
                beneath it is a judgement a reviewer cannot check -- and
                this is the one signal here that is about what a person
                said rather than what a browser recorded. */}
            {detail.defence?.required && (
              <div className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
                <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
                  Explaining their own code
                </p>

                {detail.defence.status === "not_applicable" ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    There was no substantial code to ask about.
                  </p>
                ) : detail.defence.status === "pending" ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    Asked, not completed. They may have closed the tab — this is not a
                    refusal.
                  </p>
                ) : detail.defence.status === "skipped" ? (
                  <p className="mt-2 text-sm text-[var(--warning)]">
                    Declined to explain their code.
                  </p>
                ) : (
                  <>
                    <p className="mt-2 text-sm text-[var(--text)]">
                      <span className={cn("font-mono font-semibold", scoreColor(detail.defence.defence_score))}>
                        {detail.defence.defence_score === null
                          ? "—"
                          : Math.round(detail.defence.defence_score)}
                      </span>{" "}
                      for the explanation
                      {detail.defence.grounding_score !== null && (
                        <>
                          {" · "}
                          <span
                            className={cn(
                              "font-mono font-semibold",
                              detail.defence.grounding_concern
                                ? "text-[var(--warning)]"
                                : "text-[var(--text-secondary)]",
                            )}
                          >
                            {Math.round(detail.defence.grounding_score)}
                          </span>{" "}
                          for matching the code they submitted
                        </>
                      )}
                    </p>
                    <p className="mt-1 text-xs text-[var(--text-muted)]">
                      {detail.defence.answered} of {detail.defence.asked} answered
                      {detail.defence.late ? " · submitted after the window closed" : ""}
                      {detail.defence.used_fallback_questions
                        ? " · some questions were generic rather than written from their code"
                        : ""}
                    </p>

                    {detail.defence.grounding_concern && (
                      <p className="mt-2.5 text-sm leading-relaxed text-[var(--warning)]">
                        Their explanation did not describe the code they submitted. Read the
                        answers below before reading anything into it — nerves, a second
                        language and a poor transcript all look like this.
                      </p>
                    )}

                    {(detail.defence.results ?? []).map((r: any, i: number) => (
                      <div key={i} className="mt-3 border-t border-[var(--border)] pt-2.5">
                        <p className="text-sm text-[var(--text)]">{r.question}</p>
                        {r.looking_for && (
                          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                            Looking for: {r.looking_for}
                          </p>
                        )}
                        {r.answered ? (
                          <>
                            <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-[var(--text-secondary)]">
                              “{r.answer}”
                            </p>
                            <p className="mt-1 text-xs text-[var(--text-muted)]">
                              {r.technical === null ? "Not graded" : `${Math.round(r.technical)}/100`}
                              {r.grounding !== null && r.grounding !== undefined
                                ? ` · grounding ${Math.round(r.grounding)}/100`
                                : ""}
                              {r.channel ? ` · ${r.channel}` : ""}
                            </p>
                            {(r.contradictions ?? []).map((c: string, j: number) => (
                              <p key={j} className="mt-1 text-xs text-[var(--warning)]">
                                {c}
                              </p>
                            ))}
                          </>
                        ) : (
                          <p className="mt-1.5 text-sm text-[var(--text-muted)]">Not answered.</p>
                        )}
                      </div>
                    ))}
                  </>
                )}

                <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                  Questions were written from the code they submitted, so they could not be
                  prepared for. None of this affects the assessment score, and none of it
                  feeds the integrity reading above — not being able to explain your work is
                  a competence signal, not a dishonesty one.
                </p>
              </div>
            )}

            {/* Assistant use, with the lines the share is built from.
                Permitted where the assessment allows it, so this is a
                measurement rather than a flag -- and the thing that turns
                it into a judgement is the defence score above, which asks
                whether they can account for the code whoever wrote it. */}
            {/* Cross-submission similarity. The only signal here that is
                not a browser event, and the only one that can say anything
                about an assessment with no proctoring at all. It names the
                other attempt, because "87% match" with nobody named is an
                accusation a reviewer cannot check. */}
            {detail.similarity?.compared && (
              <div className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
                <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
                  Matches other submissions
                </p>

                {(detail.similarity.matches ?? []).length === 0 ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    Compared against the rest of this assessment. Nothing matched.
                  </p>
                ) : (
                  (detail.similarity.matches ?? []).map((m: SubmissionMatch) => (
                    <div key={m.other_attempt_id} className="mt-2.5">
                      <p className="text-sm text-[var(--text)]">
                        <span
                          className={
                            m.notable
                              ? "font-semibold text-[var(--warning)]"
                              : "text-[var(--text)]"
                          }
                        >
                          {Math.round(m.similarity * 100)}%
                        </span>{" "}
                        matches attempt{" "}
                        <span className="font-mono text-xs">{m.other_attempt_id}</span>
                        {m.question_id ? ` on ${m.question_id}` : ""}.
                      </p>
                      {m.assistant_explains && (
                        // The distinction that matters most on an
                        // AI-permitted assessment. Two people who both
                        // asked an agent get the same answer back without
                        // having met, and this must not be read as
                        // collusion.
                        <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                          Both candidates had the assistant available. An agent gives
                          the same answer to the same question, so this is the expected
                          result and is not counted towards integrity.
                        </p>
                      )}
                      {!m.structural && (
                        <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                          One of the two could not be parsed, so this compares tokens
                          rather than structure. Treat it as weaker evidence.
                        </p>
                      )}
                    </div>
                  ))
                )}

                {detail.similarity.baseline_applied === false && (
                  // Below five submissions there is no sample to learn
                  // "the idiomatic answer" from, so only near-identical
                  // pairs are reportable. Saying nothing here would let
                  // "no match" read as a clean result.
                  <p className="mt-2.5 text-xs leading-relaxed text-[var(--text-muted)]">
                    Fewer than five submissions, so there is no way to tell which parts
                    are just the obvious answer. Only near-identical pairs are reported
                    — a partial copy would not show here.
                  </p>
                )}

                <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                  Starter code and whatever most of the cohort wrote anyway are removed
                  before comparing, and renaming variables does not lower it. It still
                  cannot tell convergent solutions from copied ones, and it cannot say
                  which of the two wrote it first. Open both before concluding anything.
                </p>
              </div>
            )}

            {detail.ai_usage?.available && (
              <div className="mb-5 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
                <div className="flex items-baseline justify-between">
                  <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
                    Assistant use
                  </p>
                  <AiUsageCell usage={detail.ai_usage} />
                </div>

                {!detail.ai_usage.used ? (
                  <p className="mt-2 text-sm text-[var(--text-secondary)]">
                    The assistant was available on this assessment and was not used.
                  </p>
                ) : (
                  <>
                    <p className="mt-2 text-sm text-[var(--text-secondary)]">
                      {detail.ai_usage.total_turns} message
                      {detail.ai_usage.total_turns === 1 ? "" : "s"}
                      {detail.ai_usage.by_mode
                        ? ` (${Object.entries(detail.ai_usage.by_mode)
                            .map(([mode, n]) => `${n} ${mode}`)
                            .join(", ")})`
                        : ""}
                      .
                    </p>

                    {(detail.ai_usage.per_question ?? [])
                      .filter((q: any) => q.agent_share !== null && q.matched_lines > 0)
                      .map((q: any) => (
                        <div key={q.question_id ?? "unknown"} className="mt-2.5">
                          <p className="text-sm text-[var(--text)]">
                            {Math.round((q.agent_share ?? 0) * 100)}% of the submitted code
                            matched the assistant&rsquo;s output ({q.matched_lines} of{" "}
                            {q.submitted_lines} lines).
                          </p>
                          {q.examples?.length > 0 && (
                            <ul className="mt-1 space-y-0.5">
                              {q.examples.map((line: string, i: number) => (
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

                    {(detail.ai_usage.redactions ?? 0) > 0 && (
                      <p className="mt-2.5 text-xs leading-relaxed text-[var(--text-muted)]">
                        {detail.ai_usage.redactions} request
                        {detail.ai_usage.redactions === 1 ? "" : "s"} for code in a mode that
                        does not write it. Those were refused — shown because the attempt is
                        worth seeing, not because it succeeded.
                      </p>
                    )}
                  </>
                )}

                <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                  Matching is line-by-line and approximate: renaming variables lowers it,
                  shared boilerplate raises it, and it cannot tell someone who read and
                  understood the code from someone who pasted it. The defence score is what
                  answers that.
                </p>
              </div>
            )}

            <h3 className="mb-2 text-sm font-semibold text-[var(--text-secondary)]">Proctoring timeline</h3>
            {detail.events.length === 0 ? (
              <p className="mb-5 inline-flex items-center gap-1.5 text-sm text-[var(--success)]">
                <CheckCircle2 size={14} /> No violations recorded
              </p>
            ) : (
              <ul className="mb-5 space-y-1">
                {detail.events.map((ev: any) => (
                  <li key={ev.id} className="flex items-center justify-between text-sm text-[var(--error)]">
                    <span>{FLAG_LABELS[ev.type] || ev.type}</span>
                    <span className="text-xs text-[var(--text-muted)]">{new Date(ev.at).toLocaleTimeString()}</span>
                  </li>
                ))}
              </ul>
            )}

            {/* One person's reading, kept apart from the hiring decision
                below it. A decision row's id IS the attempt id and is
                upserted, so before this existed a second recruiter's verdict
                replaced the first in place, with no record that a first
                opinion had ever been formed. */}
            {detail.review && (
              <Scorecard
                // Keyed by attempt, so opening a second candidate does not
                // inherit the first one's ratings. The form holds its own
                // state and React reconciles by position, which without this
                // means reviewing B with A's scorecard already filled in.
                key={detail.attempt.id}
                attemptId={detail.attempt.id}
                review={detail.review}
                onFiled={() => void openDetail(detail.attempt.id)}
              />
            )}

            <div className="grid grid-cols-3 gap-2 pt-2" data-testid="decision-actions">
              <Button size="sm" onClick={() => decide(detail.attempt.id, "advance")} loading={working}>Advance</Button>
              <Button size="sm" variant="secondary" onClick={() => decide(detail.attempt.id, "schedule_live")} loading={working}>Schedule</Button>
              <Button size="sm" variant="danger" onClick={() => decide(detail.attempt.id, "reject")} loading={working}>Reject</Button>
            </div>
            <p className="mt-2 text-center text-xs leading-relaxed text-[var(--text-muted)]">
              This is the decision the candidate is told about. Advance / Reject email them
              automatically. Reviews above are internal and are not replaced by it.
            </p>
          </div>
        </div>
      )}
    </AppShell>
  );
}
