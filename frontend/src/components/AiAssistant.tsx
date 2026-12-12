/**
 * The in-IDE assistant (beta).
 * Location: frontend/src/components/AiAssistant.tsx
 *
 * Ask / Plan / Agent, alongside the editor. The product bet is not the chat
 * panel -- HackerRank and CodeSignal both ship one. It is that this codebase
 * already grades a spoken defence AGAINST the submitted source, so permitting
 * an agent and then asking the candidate to account for what it wrote is a
 * measurement. Usage visibility on its own only says help was taken.
 *
 * Two things are deliberate in the UI.
 *
 * **The recording notice is permanent, not a dismissible banner.** A
 * candidate deciding whether to use agent mode is making a trade, and they
 * can only make it if the terms are in front of them at the moment of
 * choosing. Telling them once at the start and hiding it afterwards would
 * make the record a trap rather than a term.
 *
 * **A redaction is explained.** When ask mode strips a code block the reply
 * says so and names the mode that would have written it. Silently returning
 * less than the model produced reads as the assistant being broken, and the
 * candidate spends their clock rephrasing.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Bot, Loader2, Send, ShieldAlert } from "lucide-react";

import {
  askAssistant,
  getAssistModes,
  type AssistMode,
  type AssistModeInfo,
} from "../api/assist";

interface Turn {
  role: "candidate" | "assistant";
  text: string;
  mode: AssistMode;
  redacted?: boolean;
  recorded?: boolean;
}

interface Props {
  sessionId: string;
  /** Set in an employer assessment, so the recruiter panel can attribute
   *  the submission afterwards. Absent for anonymous self-practice. */
  attemptId?: string;
  questionId?: string;
  /** The editor's current contents, sent so answers are about their code. */
  code?: string;
  language?: string;
  problemStatement?: string;
}

/** Fallback if /assist/modes cannot be reached: the panel still has to work. */
const FALLBACK_MODES: AssistModeInfo[] = [
  { key: "ask", label: "Ask", description: "Explains syntax and errors. Will not write your solution.", writes_code: false },
  { key: "plan", label: "Plan", description: "Talks through approaches. Will not write code.", writes_code: false },
  { key: "agent", label: "Agent", description: "Writes code for you. Recorded, and you will be asked to explain it.", writes_code: true },
];

export default function AiAssistant({
  sessionId,
  attemptId,
  questionId,
  code,
  language = "python",
  problemStatement,
}: Props) {
  const [modes, setModes] = useState<AssistModeInfo[]>(FALLBACK_MODES);
  const [mode, setMode] = useState<AssistMode>("ask");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    getAssistModes()
      .then((res) => {
        if (!cancelled && res.modes?.length) setModes(res.modes);
      })
      .catch(() => {
        // The fallback list is already in state; a failed fetch costs the
        // exact wording, not the feature.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    // Optional call: keeping the log pinned is a nicety, and an environment
    // without Element.scrollTo must not take the whole panel down for it.
    logRef.current?.scrollTo?.({ top: logRef.current.scrollHeight });
  }, [turns, busy]);

  const active = modes.find((m) => m.key === mode) ?? FALLBACK_MODES[0];

  const send = useCallback(async () => {
    const message = draft.trim();
    if (!message || busy) return;

    setDraft("");
    setError("");
    setTurns((prev) => [...prev, { role: "candidate", text: message, mode }]);
    setBusy(true);
    try {
      const res = await askAssistant({
        session_id: sessionId,
        attempt_id: attemptId,
        message,
        mode,
        question_id: questionId,
        code,
        language,
        problem_statement: problemStatement,
      });
      setTurns((prev) => [
        ...prev,
        {
          role: "assistant",
          text: res.reply,
          mode: (res.mode as AssistMode) ?? mode,
          redacted: res.redacted,
          recorded: res.recorded,
        },
      ]);
    } catch (e: any) {
      setError(e?.response?.data?.detail || "The assistant is unavailable right now.");
    } finally {
      setBusy(false);
    }
  }, [draft, busy, mode, sessionId, attemptId, questionId, code, language, problemStatement]);

  return (
    <div className="rounded-[var(--radius-panel)] bg-[var(--surface)] p-4 shadow-[var(--shadow-md)]">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="flex items-center gap-2 text-base font-semibold text-[var(--text)]">
          <Bot size={15} className="text-[var(--text-muted)]" aria-hidden />
          Assistant
        </h3>
        <span className="rounded-[var(--radius-pill)] bg-[var(--surface-3)] px-2 py-0.5 text-2xs font-medium uppercase tracking-wide text-[var(--text-muted)]">
          Beta
        </span>
      </div>

      {/* Mode selector */}
      <div
        role="radiogroup"
        aria-label="Assistant mode"
        className="flex gap-1 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] p-1"
      >
        {modes.map((m) => (
          <button
            key={m.key}
            role="radio"
            aria-checked={mode === m.key}
            onClick={() => setMode(m.key as AssistMode)}
            className={`flex-1 rounded-[var(--radius-control)] py-1.5 text-sm font-medium transition-[background-color,border-color,color,box-shadow,transform] ${
              mode === m.key
                ? "bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-sm)]"
                : "text-[var(--text-muted)] hover:text-[var(--text)]"
            }`}
          >
            {m.label}
          </button>
        ))}
      </div>
      <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">{active.description}</p>

      {/* The terms, at the moment of choosing. Not dismissible: a record
          someone was told about once and cannot see afterwards is a trap. */}
      <p
        data-testid="assist-recording-notice"
        className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-[var(--text-muted)]"
      >
        <ShieldAlert size={12} className="mt-0.5 shrink-0" aria-hidden />
        <span>
          Every message here is recorded and shown to whoever reviews this
          attempt, along with how much of your final code came from the assistant.
          {active.writes_code && " You'll be asked to explain what it writes."}
        </span>
      </p>

      {/* Transcript */}
      <div
        ref={logRef}
        data-testid="assist-log"
        className="mt-3 max-h-72 space-y-3 overflow-y-auto"
        aria-live="polite"
      >
        {turns.length === 0 && (
          <p className="py-4 text-center text-sm text-[var(--text-muted)]">
            Ask about syntax, an error, or how to approach this.
          </p>
        )}
        {turns.map((t, i) => (
          <div key={i} className={t.role === "candidate" ? "text-right" : ""}>
            <div
              className={`inline-block max-w-[92%] whitespace-pre-wrap rounded-[var(--radius-panel)] px-3 py-2 text-left text-sm leading-relaxed ${
                t.role === "candidate"
                  ? "bg-[var(--accent-soft)] text-[var(--accent-on-soft)]"
                  : "border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-secondary)]"
              }`}
            >
              {t.text}
            </div>
            {t.role === "assistant" && t.redacted && (
              <p className="mt-1 text-xs text-[var(--text-muted)]">
                Code was removed because {t.mode} mode does not write solutions.
              </p>
            )}
            {t.role === "assistant" && t.recorded === false && (
              <p className="mt-1 text-xs text-[var(--warning)]">
                This turn could not be added to the record.
              </p>
            )}
          </div>
        ))}
        {busy && (
          <p className="flex items-center gap-2 text-sm text-[var(--text-muted)]">
            <Loader2 size={14} className="animate-spin" aria-hidden /> Thinking…
          </p>
        )}
      </div>

      {error && <p className="mt-2 text-sm text-[var(--error)]">{error}</p>}

      {/* Composer */}
      <div className="mt-3 flex gap-2">
        <label htmlFor="assist-input" className="sr-only">
          Message the assistant
        </label>
        <input
          id="assist-input"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          placeholder={active.writes_code ? "Describe what to write…" : "Ask a question…"}
          className="flex-1 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)]"
        />
        <button
          onClick={() => void send()}
          disabled={busy || !draft.trim()}
          aria-label="Send"
          className="inline-flex items-center justify-center rounded-[var(--radius-control)] bg-[var(--accent)] px-3 py-2 text-[var(--accent-contrast)] transition-colors hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]"
        >
          <Send size={15} aria-hidden />
        </button>
      </div>
    </div>
  );
}
