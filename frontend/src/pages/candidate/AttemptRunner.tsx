/**
 * AttemptRunner — secure proctored assessment-taking environment.
 * Location: frontend/src/pages/candidate/AttemptRunner.tsx
 *
 * Applies proctoring guardrails declared by the assessment (fullscreen,
 * tab-switch, copy/paste block, watermark), collects answers, and submits for
 * scoring. Degrades gracefully when a permission is unset.
 *
 * Time and persistence are both the server's: it issues the deadline when the
 * attempt starts and decides whether a submission arrived in time. The clock
 * below is display only. Work is snapshotted as it is typed, so a reload, a
 * crash or a closed laptop costs the time that passed and nothing else -- and
 * so that when the window closes there is something to mark. Before this,
 * answers lived in React state alone and there was no deadline at all.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CheckCircle2, Clock, Maximize2, ShieldCheck } from "lucide-react";
import {
  workspaceApi,
  type AnswerPayload,
  type Assessment,
  type DefenceOutcome,
} from "../../api/platform";
import { useAuth } from "../../auth/AuthContext";
import { useProctoring } from "../../hooks/useProctoring";
import AiAssistant from "../../components/AiAssistant";
import AssistAttribution from "../../components/AssistAttribution";
import AttemptCodeWorkspace, {
  questionLanguage,
  starterFor,
} from "../../components/AttemptCodeWorkspace";
import AnswerRecorder from "../../components/AnswerRecorder";
import AnswerFileUpload from "../../components/AnswerFileUpload";
import LiveInterviewDetails from "../../components/LiveInterviewDetails";
import AttemptDefence from "../../components/AttemptDefence";
import { disposeRunner } from "../../lib/codeRunner";
import { formatRemaining, useAttemptClock } from "../../hooks/useAttemptClock";
import { Badge, Button, Textarea } from "../../ui";

/** Under this many seconds the clock turns red and stops being ignorable. */
const URGENT_SECONDS = 120;

export default function AttemptRunner() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const navigate = useNavigate();
  const { user } = useAuth();

  const [attemptId, setAttemptId] = useState<string | null>(null);
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [started, setStarted] = useState(false);
  const [answers, setAnswers] = useState<Record<string, any>>({});
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<number | null>(null);
  const [expired, setExpired] = useState(false);
  // The defence stage runs after submit, between the answers being scored
  // and the score being shown. Two separate pieces of state because "still
  // to do" and "done, here is how it went" are different things, and an
  // attempt where the defence failed has neither.
  const [defencePending, setDefencePending] = useState(false);
  const [defence, setDefence] = useState<DefenceOutcome | null>(null);
  const [resumed, setResumed] = useState(false);
  const [deadline, setDeadline] = useState<string | null>(null);
  const [serverNow, setServerNow] = useState<string | null>(null);
  const [error, setError] = useState("");

  const permissions = assessment?.permissions ?? null;
  const { fullscreen, violations, enterFullscreen, report } = useProctoring(
    attemptId,
    permissions,
    started,
  );

  const questions = useMemo(() => (assessment?.sections ?? []).flatMap((s) => s.questions), [assessment]);

  // Read through refs by the autosave and expiry callbacks, which are created
  // once and must still see the latest answers rather than a stale closure.
  const answersRef = useRef(answers);
  answersRef.current = answers;
  // Recorded answers are a second map rather than a value in `answers`,
  // because a spoken question has both an object key and optional typed
  // notes, and squeezing the two into one slot would mean one of them
  // silently winning.
  const [recordings, setRecordings] = useState<Record<string, string>>({});
  const recordingsRef = useRef(recordings);
  recordingsRef.current = recordings;
  // Only for showing the candidate what they attached; the answer
  // carries the object key, not the name.
  const [uploadedNames, setUploadedNames] = useState<Record<string, string>>({});
  const questionsRef = useRef(questions);
  questionsRef.current = questions;
  const attemptIdRef = useRef<string | null>(null);
  attemptIdRef.current = attemptId;

  /** The wire shape, built from whatever is on screen right now. */
  const buildPayload = useCallback((): AnswerPayload[] => {
    const current = answersRef.current;
    return questionsRef.current.map((q) => {
      if (q.type === "mcq")
        return { question_id: q.id, type: "mcq", selected_option_ids: current[q.id] ? [current[q.id]] : [] };
      if (q.type === "coding")
        return {
          question_id: q.id,
          type: "coding",
          code: current[q.id] || "",
          // The question's own language rather than a hardcoded "python".
          // Unchanged for every question that ships no starter code, which
          // is what the constant was standing in for.
          language: questionLanguage(q),
        };
      const ref = recordingsRef.current[q.id];
      return {
        question_id: q.id,
        type: q.type,
        transcript: current[q.id] || "",
        ...(ref ? { file_ref: ref } : {}),
      };
    });
  }, []);

  const submit = useCallback(
    async (auto = false) => {
      const id = attemptIdRef.current;
      if (!id) return;
      setSubmitting(true);
      try {
        const res = await workspaceApi.submit(id, buildPayload());
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        setExpired(Boolean(res.expired) || auto);
        // Set before the score, so the result screen is never painted and
        // then replaced by a stage nobody was warned about.
        setDefencePending(Boolean(res.defence_required));
        setResult(res.overall_score);
      } catch (e: any) {
        setError(e?.response?.data?.detail || "Submission failed.");
      } finally {
        setSubmitting(false);
      }
    },
    [buildPayload],
  );

  const { secondsRemaining, saveState, lastSavedAt, scheduleSave, flush } = useAttemptClock({
    deadline,
    serverNow,
    active: started && result === null,
    onAutosave: async () => {
      const id = attemptIdRef.current;
      if (!id) return;
      await workspaceApi.autosave(id, buildPayload());
    },
    // At zero the attempt is over whether or not anyone pressed anything. The
    // server would score the last snapshot regardless; submitting here means
    // the candidate sees their result instead of a dead page.
    onExpire: () => void submit(true),
  });

  const begin = useCallback(async () => {
    if (!assignmentId) return;
    try {
      const res = await workspaceApi.startAttempt(assignmentId);
      setAttemptId(res.attempt_id);
      setAssessment(res.assessment);
      setDeadline(res.deadline);
      setServerNow(res.server_now);
      setResumed(Boolean(res.resumed));

      // Put back whatever the last snapshot held. Mapped out of the wire
      // shape and back into the one the inputs use.
      const restored: Record<string, any> = {};
      const restoredRecordings: Record<string, string> = {};
      for (const a of res.restored_answers ?? []) {
        if (a.type === "mcq") restored[a.question_id] = a.selected_option_ids?.[0] ?? "";
        else if (a.type === "coding") restored[a.question_id] = a.code ?? "";
        else restored[a.question_id] = a.transcript ?? "";
        // A recording survives a resume: the audio is already on the
        // server, so re-recording should be a choice rather than the only
        // way to have an answer again.
        if (a.file_ref) restoredRecordings[a.question_id] = a.file_ref;
      }

      // Seed coding questions from their starter code -- but only where the
      // candidate has nothing of their own. A resumed attempt whose snapshot
      // holds an empty string for a question is someone who deleted the
      // scaffold on purpose, and putting it back would overwrite a decision
      // with a default. Hence the `in` check rather than a falsy one.
      for (const section of res.assessment.sections ?? []) {
        for (const q of section.questions) {
          if (q.type !== "coding" || q.id in restored) continue;
          const starter = starterFor(q);
          if (starter) restored[q.id] = starter;
        }
      }

      if (Object.keys(restored).length) setAnswers(restored);
      if (Object.keys(restoredRecordings).length) setRecordings(restoredRecordings);

      setStarted(true);
      if (res.assessment.permissions?.force_fullscreen) await enterFullscreen();
    } catch (e: any) {
      setError(e?.response?.data?.detail || "Could not start the assessment.");
    }
  }, [assignmentId, enterFullscreen]);

  useEffect(() => () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    // One owner for the shared Pyodide worker. Several coding questions can
    // be on screen at once and they share one interpreter, so the teardown
    // belongs to the screen rather than to any one of them.
    disposeRunner();
  }, []);

  const setAnswer = (qid: string, value: any) => {
    setAnswers((prev) => ({ ...prev, [qid]: value }));
    scheduleSave();
  };

  /* ── Pre-start gate ── */
  if (!started) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4">
        <div className="bg-grid pointer-events-none fixed inset-0 opacity-50" />
        <div className="relative w-full max-w-md rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-8 text-center shadow-[var(--shadow-lg)] animate-scale-in">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-[var(--radius-panel)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)]">
            <ShieldCheck size={22} />
          </div>
          <h1 className="text-xl font-semibold text-[var(--text)]">Secure assessment</h1>
          <p className="mt-2 text-sm leading-relaxed text-[var(--text-muted)]">
            This assessment is proctored. Once you begin, tab switching, leaving fullscreen, and
            copy / paste may be monitored and reported to the employer.
          </p>
          {error && (
            <p className="mt-4 rounded-[var(--radius-control)] bg-[var(--error-soft)] px-3 py-2 text-sm text-[var(--error)]">
              {error}
            </p>
          )}
          <Button className="mt-6 w-full" size="lg" onClick={begin}>
            Begin assessment
          </Button>
          <button onClick={() => navigate("/workspace")} className="mt-3 text-sm text-[var(--text-muted)] hover:text-[var(--text)]">
            Cancel
          </button>
        </div>
      </div>
    );
  }

  /* ── Defence ──
     After the answers are scored and before the score is shown. Scoring is
     already done and stored by this point, so anything that goes wrong here
     costs the defence and not the attempt. */
  if (result !== null && defencePending && attemptId) {
    return (
      <AttemptDefence
        attemptId={attemptId}
        onComplete={(outcome) => {
          setDefence(outcome);
          setDefencePending(false);
        }}
      />
    );
  }

  /* ── Result ── */
  if (result !== null) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4">
        <div className="w-full max-w-lg rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-8 text-center shadow-[var(--shadow-lg)] animate-scale-in">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-[var(--radius-pill)] bg-[var(--success-soft)] text-[var(--success)]">
            <CheckCircle2 size={24} />
          </div>
          <h1 className="text-xl font-semibold text-[var(--text)]">
            {expired ? "Time's up" : "Submitted"}
          </h1>
          <p className="mt-1 text-sm text-[var(--text-muted)]">
            {expired
              ? "The window closed, so your last saved answers were submitted for you."
              : "Your responses were sent to the employer."}
          </p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">Percentage of available points earned.</p>
          <p className="mt-6 font-mono text-5xl font-semibold text-[var(--accent)]">
            {Math.round(result)}<span className="text-xl text-[var(--text-muted)]">/100</span>
          </p>
          {/* The number the employer will be shown, shown to them. Renders
              nothing unless the assistant was actually offered. */}
          {attemptId && <AssistAttribution attemptId={attemptId} />}

          {/* How the defence went, with the per-question notes.
              Shown to the candidate because being told which of your claims
              did not match your own code is the only part of an assessment
              result that teaches you anything -- and because the employer is
              being shown the same two numbers. */}
          {defence && defence.status === "completed" && (
            <div
              className="mt-6 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3 text-left"
              data-testid="defence-outcome"
            >
              <p className="text-xs uppercase tracking-wide text-[var(--text-muted)]">
                Explaining your code
              </p>
              <p className="mt-2 text-sm text-[var(--text)]">
                {defence.defence_score === null
                  ? "Your answers could not be graded."
                  : `${Math.round(defence.defence_score)}/100 across ${defence.asked} question${
                      defence.asked === 1 ? "" : "s"
                    }`}
                {defence.grounding_score !== null && (
                  <>
                    {" · "}
                    <span className="text-[var(--text-secondary)]">
                      {Math.round(defence.grounding_score)}/100 for matching the code
                      you submitted
                    </span>
                  </>
                )}
              </p>
              {defence.answered < defence.asked && (
                <p className="mt-1 text-xs text-[var(--text-muted)]">
                  {defence.answered} of {defence.asked} answered. Unanswered questions
                  score zero.
                </p>
              )}
              {defence.results
                .filter((r) => r.answered && (r.feedback || r.contradictions.length > 0))
                .map((r, i) => (
                  <div key={i} className="mt-3 border-t border-[var(--border)] pt-2.5">
                    <p className="text-xs text-[var(--text-muted)]">{r.question}</p>
                    {r.feedback && (
                      <p className="mt-1 text-sm leading-relaxed text-[var(--text-secondary)]">
                        {r.feedback}
                      </p>
                    )}
                    {r.contradictions.map((c, j) => (
                      <p key={j} className="mt-1 text-xs text-[var(--warning)]">
                        {c}
                      </p>
                    ))}
                  </div>
                ))}
            </div>
          )}

          <Button className="mt-8" onClick={() => navigate("/workspace")}>
            Back to workspace
          </Button>
        </div>
      </div>
    );
  }

  /* ── Active runner ── */
  return (
    <div className="relative min-h-screen select-none bg-[var(--background)]">
      {/* Watermark */}
      {permissions?.watermark && (
        <div className="pointer-events-none fixed inset-0 z-30 overflow-hidden opacity-[0.045]">
          <div className="grid -rotate-[24deg] scale-150 grid-cols-3 gap-16">
            {Array.from({ length: 36 }).map((_, i) => (
              <span key={i} className="whitespace-nowrap text-base font-semibold text-[var(--text)]">
                {user?.username} · {new Date().toLocaleDateString()}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Proctoring bar */}
      <header className="sticky top-0 z-50 border-b border-[var(--border)] glass">
        <div className="mx-auto flex h-13 max-w-3xl items-center justify-between px-5 py-2.5">
          <h1 className="truncate text-sm font-semibold text-[var(--text)]">{assessment?.title}</h1>
          <div className="flex items-center gap-3 text-xs">
            {/* The save indicator is not decoration. It is the only evidence a
                candidate has that leaving the page is safe, and the only
                warning they get when it is not. */}
            <span
              className="tabular text-[var(--text-muted)]"
              aria-live="polite"
              data-testid="save-state"
            >
              {saveState === "saving" && "Saving…"}
              {saveState === "saved" &&
                `Saved ${lastSavedAt ? lastSavedAt.toLocaleTimeString() : ""}`}
              {saveState === "error" && (
                <span className="text-[var(--error)]">Not saved — check your connection</span>
              )}
            </span>
            {secondsRemaining !== null && (
              <span
                // role=timer so a screen reader can find it; aria-live off,
                // because announcing every second would be unusable.
                role="timer"
                aria-live="off"
                aria-label={`${Math.floor(secondsRemaining / 60)} minutes remaining`}
                data-testid="time-remaining"
                className={`inline-flex items-center gap-1.5 tabular font-semibold ${
                  secondsRemaining <= URGENT_SECONDS ? "text-[var(--error)]" : "text-[var(--text)]"
                }`}
              >
                <Clock size={13} aria-hidden />
                {formatRemaining(secondsRemaining)}
              </span>
            )}
            {permissions?.force_fullscreen &&
              (fullscreen ? (
                <Badge tone="success" dot>Fullscreen</Badge>
              ) : (
                <Badge tone="error" dot>Not fullscreen</Badge>
              ))}
            {violations > 0 && <Badge tone="warning">{violations} flag{violations > 1 ? "s" : ""}</Badge>}
          </div>
        </div>
      </header>

      {/* Fullscreen nudge */}
      {permissions?.force_fullscreen && !fullscreen && (
        <div className="flex items-center justify-center gap-2 bg-[var(--error)] px-4 py-2 text-sm text-white">
          You left fullscreen — this was recorded.
          <button onClick={enterFullscreen} className="inline-flex items-center gap-1 font-semibold underline">
            <Maximize2 size={13} /> Re-enter
          </button>
        </div>
      )}

      <main className="relative z-40 mx-auto max-w-3xl px-5 py-8">
        <div className="space-y-5">
          {resumed && (
            <div
              role="status"
              className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3 text-sm text-[var(--text-secondary)]"
            >
              Picked up where you left off. Your answers were restored — the clock kept running
              while you were away.
            </div>
          )}

          {questions.map((q, idx) => (
            <div key={q.id} className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-sm)]">
              <div className="mb-3 flex items-center gap-2">
                <Badge tone="accent">{q.type}</Badge>
                <span className="text-xs text-[var(--text-muted)]">Question {idx + 1} of {questions.length}</span>
              </div>
              <p className="mb-4 whitespace-pre-wrap font-medium text-[var(--text)]">{q.prompt}</p>

              {q.type === "mcq" && q.options ? (
                <div className="space-y-2">
                  {q.options.map((o) => {
                    const selected = answers[q.id] === o.id;
                    return (
                      <label
                        key={o.id}
                        className={`flex cursor-pointer items-center gap-3 rounded-[var(--radius-control)] border px-4 py-3 text-sm transition-[background-color,border-color,color,box-shadow,transform] ${
                          selected
                            ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                            : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                        }`}
                      >
                        <input
                          type="radio"
                          name={q.id}
                          checked={selected}
                          onChange={() => setAnswer(q.id, o.id)}
                          className="accent-[var(--accent)]"
                        />
                        {o.text}
                      </label>
                    );
                  })}
                </div>
              ) : q.type === "coding" ? (
                /* A real editor, the question's own starter code, and the
                   sample tests the backend was already sending and nobody
                   was reading. See AttemptCodeWorkspace for why the run is
                   local-only and why the clipboard guard lives there. */
                <AttemptCodeWorkspace
                  question={q}
                  value={answers[q.id] ?? ""}
                  onChange={(code) => setAnswer(q.id, code)}
                  blockCopyPaste={Boolean(permissions?.block_copy_paste)}
                  onClipboardBlocked={(action) =>
                    report(
                      action === "paste" ? "paste_blocked" : "copy_blocked",
                      `${action} attempt in the code editor`,
                    )
                  }
                />
              ) : q.type === "video_answer" ? (
                /* The branch this question type never had. The bank produces
                   video_answer questions and the scorer scores them, but with
                   no case here they fell through to the textarea below --
                   so a candidate asked to speak was quietly asked to type. */
                <div className="space-y-3">
                  {attemptId && (
                    <AnswerRecorder
                      attemptId={attemptId}
                      questionId={q.id}
                      existingRef={recordings[q.id] ?? null}
                      onStored={(fileRef: string) => {
                        setRecordings((prev) => ({ ...prev, [q.id]: fileRef }));
                        scheduleSave();
                      }}
                    />
                  )}
                  <Textarea
                    rows={3}
                    value={answers[q.id] || ""}
                    onChange={(e) => setAnswer(q.id, e.target.value)}
                    placeholder="Anything you want to add in writing (optional)…"
                    className="text-sm"
                  />
                </div>
              ) : q.type === "live_interview" ? (
                /* Not a scheduling UI -- the employer books the time, as
                   they already could. This is the candidate's view of it,
                   which did not exist: listing slots was employer-only, so
                   the meeting link was generated for someone who could not
                   see it. */
                <LiveInterviewDetails questionPrompt={q.prompt} />
              ) : q.type === "file_upload" ? (
                /* The other branch this codebase did not have. Nothing could
                   author a file_upload question until now, so nothing
                   rendered one -- it fell through to a textarea, which asks
                   for a take-home submission and gives nowhere to put it. */
                <div className="space-y-3">
                  {attemptId && (
                    <AnswerFileUpload
                      attemptId={attemptId}
                      questionId={q.id}
                      existingName={uploadedNames[q.id] ?? null}
                      onStored={(fileRef, filename) => {
                        setRecordings((prev) => ({ ...prev, [q.id]: fileRef }));
                        setUploadedNames((prev) => ({ ...prev, [q.id]: filename }));
                        scheduleSave();
                      }}
                    />
                  )}
                  <Textarea
                    rows={3}
                    value={answers[q.id] || ""}
                    onChange={(e) => setAnswer(q.id, e.target.value)}
                    placeholder="Anything you want to say about what you uploaded (optional)…"
                    className="text-sm"
                  />
                </div>
              ) : q.type === "system_design" ? (
                /* A design answer used to get the same five-row box as every
                   other question, captioned "Type your answer…".

                   There is a DiagramCanvas in this codebase and it is
                   deliberately NOT used here. It is a cross-origin iframe to
                   excalidraw.com that cannot read its own pixels -- the
                   practice flow only ever sees it via whole-screen capture --
                   and the grader scores the written answer, not a picture. In
                   a proctored attempt an embedded third-party collaborative
                   board would also be somewhere to paste a prepared design.

                   So: room to write, and the three things the rubric actually
                   looks for, quoted from the grader rather than invented. It
                   scores 0-19 when no design reasoning is present, which is
                   worth knowing before you answer rather than after. */
                <div className="space-y-2">
                  <Textarea
                    rows={14}
                    value={answers[q.id] || ""}
                    onChange={(e) => setAnswer(q.id, e.target.value)}
                    placeholder={
                      "Describe your design in writing — components and how they " +
                      "fit together, how it behaves as load grows, and the " +
                      "trade-offs you chose and why."
                    }
                    className="text-sm"
                  />
                  <p className="text-xs text-[var(--text-muted)]">
                    Scored on architecture quality, scalability reasoning and
                    explicit trade-offs. An answer that describes components without
                    reasoning about them scores poorly, so say why as well as what.
                  </p>
                </div>
              ) : (
                <Textarea
                  rows={5}
                  value={answers[q.id] || ""}
                  onChange={(e) => setAnswer(q.id, e.target.value)}
                  placeholder="Type your answer…"
                  className="text-sm"
                />
              )}

              {/* The assistant, on coding questions only, and only when the
                  assessment allows it. Keyed by attempt so the recruiter
                  panel can attribute the submission afterwards.
                  Using it is permitted; what the panel reports is how much
                  of the final code came from it, which is a different and
                  more useful thing than whether help was taken at all. */}
              {q.type === "coding" && attemptId && permissions?.allow_ai_assistant && (
                <div className="mt-4">
                  <AiAssistant
                    sessionId={attemptId}
                    attemptId={attemptId}
                    questionId={q.id}
                    code={answers[q.id] || ""}
                    language="python"
                    problemStatement={q.prompt}
                  />
                </div>
              )}
            </div>
          ))}

          {error && <p className="text-sm text-[var(--error)]">{error}</p>}

          <Button
            size="lg"
            className="w-full"
            // Flush before submitting so the snapshot on the server matches
            // what is on screen. If the submit then fails, the autosave is
            // what gets scored when the window closes -- it has to be current.
            onClick={async () => {
              await flush();
              await submit();
            }}
            loading={submitting}
          >
            Submit assessment
          </Button>
        </div>
      </main>
    </div>
  );
}
