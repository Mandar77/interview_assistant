/**
 * Defending your own code, out loud.
 * Location: frontend/src/components/CodeDefence.tsx
 *
 * By late 2026 the market measures something different. CodeSignal's agentic
 * assessments have candidates use Claude Code or Cursor and then explain
 * their decisions to a human reviewer; Karat sells "live AI-native
 * scenarios". The question is no longer "can you write this unaided" but "do
 * you understand what you shipped".
 *
 * Everyone is bolting a spoken-explanation layer onto a code grader. This
 * product already has the spoken layer -- streaming transcription and five
 * independent evaluation engines -- so it approaches the same destination
 * from the harder side.
 *
 * The flow: write the solution however you like, AI included, then answer
 * questions generated from the code you actually submitted. Those questions
 * cannot be prepared for, which is the whole point -- they measure
 * comprehension rather than recall.
 *
 * Each answer is spoken through the same WebSocket the rest of the interview
 * uses, with the defence question's own id, so the transcripts arrive in the
 * session payload alongside everything else and are graded by the engines
 * that already exist. No second scoring path: two definitions of a good
 * answer would be worse than one.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, Loader2, MessageSquare, Mic, Square } from "lucide-react";

import { getDefenceQuestions, type DefenceQuestion } from "../api/config";

/**
 * The transcriber id for one defence answer.
 *
 * Defined here beside its parser so the two cannot drift. The owning
 * question id is embedded because the results page needs it to find the code
 * this answer explains -- a grader handed the explanation without the code
 * is back to judging whether it sounds plausible.
 */
export function defenceAnswerId(questionId: string, index: number): string {
  return `defence::${questionId}::${index}`;
}

/** The question id inside a defence answer id, or null if it is not one. */
export function ownerQuestionId(answerId: string): string | null {
  if (!answerId?.startsWith("defence::")) return null;
  const parts = answerId.split("::");
  // Exactly three parts, and a non-empty middle. A question id containing
  // "::" would split further; returning null there is correct, because the
  // id we would reconstruct could match the wrong question.
  return parts.length === 3 && parts[1] ? parts[1] : null;
}

/** Human labels for the focus tags the generator attaches. */
const FOCUS_LABELS: Record<string, string> = {
  design_choice: "Design choice",
  edge_case: "Edge case",
  complexity: "Cost",
  failure_mode: "Failure mode",
  alternative: "Alternative",
};

interface Props {
  /** The interview question this solution answers.
   *
   * Travels into the transcriber id so the results page can find its way
   * back to the code afterwards. Without it a defence transcript is just a
   * loose answer, and the grader cannot be given the code it is an
   * explanation OF -- which is the whole point of grading it. */
  questionId: string;
  code: string;
  language: string;
  problemStatement?: string;
  /** Whether the transcriber is connected. Without it, nothing is recorded. */
  connected: boolean;
  /** Open a question on the transcriber. Same call the main flow uses. */
  onStartQuestion: (questionId: string, questionText: string) => void;
  /** Close it, flushing the final transcript. */
  onEndQuestion: () => void;
  /** Fired once every question has been answered. */
  onComplete?: () => void;
}

type Phase = "idle" | "loading" | "ready" | "failed";

export default function CodeDefence({
  questionId,
  code,
  language,
  problemStatement,
  connected,
  onStartQuestion,
  onEndQuestion,
  onComplete,
}: Props) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [questions, setQuestions] = useState<DefenceQuestion[]>([]);
  const [usedFallback, setUsedFallback] = useState(false);
  const [index, setIndex] = useState(0);
  const [recording, setRecording] = useState(false);
  const [answered, setAnswered] = useState<Set<number>>(new Set());
  const [error, setError] = useState("");

  const begin = useCallback(async () => {
    setPhase("loading");
    setError("");
    try {
      const res = await getDefenceQuestions({
        code,
        language,
        problem_statement: problemStatement,
        num_questions: 3,
      });
      setQuestions(res.questions);
      setUsedFallback(res.used_fallback);
      setPhase(res.questions.length ? "ready" : "failed");
    } catch (e: any) {
      // The backend falls back rather than failing, so reaching here means
      // the request itself did not land.
      setError(e?.response?.data?.detail || "Couldn't prepare the questions. Try again.");
      setPhase("failed");
    }
  }, [code, language, problemStatement]);

  // Closing the transcriber is not optional. Unmounting mid-answer with the
  // question still open would leave the session waiting for a transcript
  // that never arrives, and the engines would score silence.
  //
  // Read through refs with an empty dependency list, so this fires ONLY on
  // unmount. With [recording] in the deps it also fired every time recording
  // changed, which closed the question a second time on every normal
  // answer -- the tests caught it as onEndQuestion being called twice.
  const recordingRef = useRef(recording);
  recordingRef.current = recording;
  const endRef = useRef(onEndQuestion);
  endRef.current = onEndQuestion;
  useEffect(
    () => () => {
      if (recordingRef.current) endRef.current();
    },
    [],
  );

  const current = questions[index];
  const allAnswered = questions.length > 0 && answered.size === questions.length;

  const start = () => {
    if (!current || !connected) return;
    onStartQuestion(defenceAnswerId(questionId, index), current.question);
    setRecording(true);
  };

  const stop = () => {
    if (!recording) return;
    onEndQuestion();
    setRecording(false);
    setAnswered((prev) => new Set(prev).add(index));
  };

  const next = () => {
    if (index < questions.length - 1) setIndex(index + 1);
    else onComplete?.();
  };

  /* ── Entry ── */
  if (phase === "idle") {
    return (
      <Shell>
        <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
          Now talk me through what you wrote. The questions come from your own code, so
          there is nothing to revise for — and it does not matter whether you used an AI
          to write it. What is being measured is whether you can account for it.
        </p>
        <button
          onClick={begin}
          disabled={!code.trim()}
          className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-[var(--radius-control)] bg-[var(--accent)] px-5 py-2.5 text-sm font-medium text-[var(--accent-contrast)] transition-colors hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]"
        >
          <MessageSquare size={15} aria-hidden />
          Defend this solution
        </button>
        {!code.trim() && (
          <p className="mt-2 text-xs text-[var(--text-muted)]">Write some code first.</p>
        )}
      </Shell>
    );
  }

  if (phase === "loading") {
    return (
      <Shell>
        <div className="flex items-center gap-2.5 text-sm text-[var(--text-secondary)]">
          <Loader2 size={15} className="animate-spin" aria-hidden />
          Reading your solution…
        </div>
      </Shell>
    );
  }

  if (phase === "failed") {
    return (
      <Shell>
        <p className="text-sm text-[var(--error)]">{error || "Couldn't prepare the questions."}</p>
        <button
          onClick={begin}
          className="mt-3 text-sm font-medium text-[var(--accent)] hover:underline"
        >
          Try again
        </button>
      </Shell>
    );
  }

  /* ── Questions ── */
  return (
    <Shell>
      {usedFallback && (
        <div className="mb-3 flex items-start gap-2 rounded-[var(--radius-control)] border border-[var(--warning)] bg-[var(--warning-soft)] px-3 py-2">
          <AlertTriangle size={13} className="mt-0.5 shrink-0 text-[var(--warning)]" aria-hidden />
          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
            These are general questions, not ones drawn from your code — the model couldn't
            be reached. Still worth answering, but they aren't tailored.
          </p>
        </div>
      )}

      <div className="mb-2 flex items-center justify-between">
        <span className="text-2xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
          {FOCUS_LABELS[current.focus] ?? "Question"}
        </span>
        <span className="tabular text-xs text-[var(--text-muted)]">
          {index + 1} of {questions.length}
        </span>
      </div>

      <p className="text-base leading-relaxed text-[var(--text)]">{current.question}</p>

      <div className="mt-4 flex gap-2">
        <button
          onClick={start}
          disabled={recording || !connected || answered.has(index)}
          className="inline-flex flex-1 items-center justify-center gap-2 rounded-[var(--radius-control)] bg-[var(--accent)] px-4 py-2 text-sm font-medium text-[var(--accent-contrast)] transition-colors hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]"
        >
          <Mic size={14} aria-hidden />
          {recording ? "Recording…" : answered.has(index) ? "Answered" : "Answer"}
        </button>
        <button
          onClick={stop}
          disabled={!recording}
          className="inline-flex flex-1 items-center justify-center gap-2 rounded-[var(--radius-control)] border border-[var(--border-strong)] bg-[var(--surface-2)] px-4 py-2 text-sm font-medium text-[var(--text)] transition-colors hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]"
        >
          <Square size={12} aria-hidden />
          Done
        </button>
      </div>

      {!connected && (
        <p className="mt-2 text-xs text-[var(--error)]">
          The transcriber isn't connected, so nothing would be recorded.
        </p>
      )}

      {/* `looking_for` is deliberately shown only AFTER the answer. Before it,
          it is the answer; after it, it is the feedback. */}
      {answered.has(index) && current.looking_for && (
        <div className="mt-3 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2">
          <p className="text-2xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
            What a strong answer covers
          </p>
          <p className="mt-1 text-sm leading-relaxed text-[var(--text-secondary)]">
            {current.looking_for}
          </p>
        </div>
      )}

      {answered.has(index) && (
        <button
          onClick={next}
          className="mt-3 inline-flex w-full items-center justify-center gap-2 text-sm font-medium text-[var(--accent)] hover:underline"
        >
          {index < questions.length - 1 ? "Next question" : "Finish defence"}
        </button>
      )}

      {allAnswered && (
        <p className="mt-3 inline-flex items-center gap-1.5 text-xs text-[var(--success)]">
          <Check size={13} aria-hidden /> All {questions.length} answered.
        </p>
      )}
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-[var(--radius-panel)] bg-[var(--surface)] p-4 shadow-[var(--shadow-md)]">
      <h3 className="mb-3 flex items-center gap-2 text-base font-semibold text-[var(--text)]">
        <MessageSquare size={15} className="text-[var(--text-muted)]" aria-hidden />
        Defend your solution
      </h3>
      {children}
    </div>
  );
}
