/**
 * Defending your code at the end of an employer assessment.
 * Location: frontend/src/components/AttemptDefence.tsx
 *
 * The practice interview has had this for a while. The employer assessment --
 * the flow every real candidate takes -- did not, while the builder, the
 * AI-assisted starter template and the recruiter panel all told their readers
 * that it did. This is that stage.
 *
 * Why it is a separate component from CodeDefence
 * -----------------------------------------------
 * CodeDefence lives inside a live interview: the transcriber is already open,
 * the session owns it, and the component borrows it. Here there is no
 * interview and no session -- the attempt was submitted a second ago, scoring
 * is done, and this stage has to stand up its own capture and survive without
 * it. Merging them would mean one component with two lifecycles and two
 * failure modes, which is how both end up subtly broken.
 *
 * Spoken, with typing underneath
 * ------------------------------
 * The text box is always there and is always what gets submitted. The
 * microphone fills it; it does not bypass it. Three things fall out of that
 * arrangement, and all three matter more than they look:
 *
 *   - A dead microphone, a denied permission or a speech service that is down
 *     costs the candidate nothing. Without a fallback, a hardware fault
 *     silently collapses the entire measurement this product is built on.
 *   - Transcription is imperfect, and being marked on a garbled transcript of
 *     your own words is the single most enraging thing an assessment can do.
 *     Here you can read it and fix it before it is graded.
 *   - Whether it arrived spoken or typed is recorded either way, so a reviewer
 *     can see it and a cohort that all fell back to typing reads as a broken
 *     microphone path rather than a cohort of people who would not speak.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Loader2, Mic, Square } from "lucide-react";

import {
  workspaceApi,
  type DefenceAnswerPayload,
  type DefenceOutcome,
  type DefenceQuestionCard,
} from "../api/platform";
import { useSpeechWebSocket } from "../hooks/useSpeechWebSocket";
import { Badge, Button, Textarea } from "../ui";

/** Human labels for the focus tags the generator attaches. */
const FOCUS_LABELS: Record<string, string> = {
  design_choice: "Design choice",
  edge_case: "Edge case",
  complexity: "Cost",
  failure_mode: "Failure mode",
  alternative: "Alternative",
};

/**
 * How long to wait for a final transcript after the recorder stops.
 *
 * The socket only reports `question_ended` when it has words; silence
 * produces nothing at all. Without this the UI would sit on "Transcribing…"
 * forever for anyone whose microphone was muted, which is exactly the
 * situation the text box exists for.
 */
const TRANSCRIBE_TIMEOUT_MS = 15_000;

/**
 * The id one answer is tracked under, here and on the transcriber.
 *
 * One function so the two cannot drift: the socket echoes this id back with
 * the final transcript, and a mismatch would file someone's answer under a
 * question they were never asked. Hyphens rather than colons because this
 * also lands in the speech service's logs.
 */
const key = (q: { item: number; index: number }) => `defence-${q.item}-${q.index}`;

type Phase = "loading" | "answering" | "grading" | "failed" | "none";

interface Props {
  attemptId: string;
  /** Called once this stage is over, however it ended. The outcome is null
   *  when there was nothing to defend or the candidate declined. */
  onComplete: (outcome: DefenceOutcome | null) => void;
}

export default function AttemptDefence({ attemptId, onComplete }: Props) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [questions, setQuestions] = useState<DefenceQuestionCard[]>([]);
  const [usedFallback, setUsedFallback] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [spoken, setSpoken] = useState<Record<string, boolean>>({});
  const [current, setCurrent] = useState(0);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [micError, setMicError] = useState("");
  const [error, setError] = useState("");
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const timeoutRef = useRef<number | null>(null);
  const submittedRef = useRef(false);
  const answersRef = useRef(answers);
  answersRef.current = answers;
  const spokenRef = useRef(spoken);
  spokenRef.current = spoken;
  const questionsRef = useRef(questions);
  questionsRef.current = questions;

  /** A transcript landed for one question. Appended, not replaced: someone
   *  who records twice is adding to their answer, not starting over. */
  const applyTranscript = useCallback((id: string, text: string) => {
    const clean = (text || "").trim();
    if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    setTranscribing(false);
    if (!clean) return;
    setAnswers((prev) => ({
      ...prev,
      [id]: prev[id] ? `${prev[id]} ${clean}` : clean,
    }));
    setSpoken((prev) => ({ ...prev, [id]: true }));
  }, []);

  // The transcriber. Keyed by attempt because there is no interview session
  // here to borrow one from. If it never connects, `isConnected` stays false,
  // the microphone button says why, and the text box carries the stage.
  const { isConnected, sendAudioChunk, startQuestion, endQuestion } = useSpeechWebSocket({
    sessionId: attemptId,
    onQuestionEnded: (questionId, finalTranscript) => {
      applyTranscript(questionId, finalTranscript);
    },
    onError: (message) => setMicError(message),
  });

  /* ── Load the questions ── */
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await workspaceApi.startDefence(attemptId);
        if (cancelled) return;
        if (res.status === "not_applicable" || !res.questions?.length) {
          // Nothing substantial enough to ask about. Not an error and not
          // worth a screen -- move straight on to the result.
          setPhase("none");
          onComplete(null);
          return;
        }
        setQuestions(res.questions);
        setUsedFallback(Boolean(res.used_fallback_questions));
        setSecondsLeft(
          typeof res.seconds_remaining === "number" ? res.seconds_remaining : null,
        );
        setPhase("answering");
      } catch (e: any) {
        if (cancelled) return;
        setError(
          e?.response?.data?.detail ||
            "The defence questions could not be loaded.",
        );
        setPhase("failed");
      }
    })();
    return () => {
      cancelled = true;
    };
    // attemptId only: onComplete is recreated by the parent on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attemptId]);

  const payload = useCallback((): DefenceAnswerPayload[] => {
    return questionsRef.current.map((q) => ({
      item: q.item,
      index: q.index,
      answer: answersRef.current[key(q)] || "",
      channel: spokenRef.current[key(q)] ? "spoken" : "typed",
    }));
  }, []);

  const stopRecording = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") recorder.stop();
    streamRef.current?.getTracks().forEach((t) => t.stop());
    recorderRef.current = null;
    streamRef.current = null;
    setRecording(false);
  }, []);

  const finish = useCallback(
    async (auto = false) => {
      if (submittedRef.current) return;
      submittedRef.current = true;
      stopRecording();
      setPhase("grading");
      try {
        const outcome = await workspaceApi.submitDefence(attemptId, payload());
        onComplete(outcome);
      } catch (e: any) {
        // The attempt itself is already submitted and scored, so a failure
        // here costs the defence and nothing else. Saying so and moving on
        // beats trapping someone on a screen they cannot leave.
        setError(
          e?.response?.data?.detail ||
            (auto
              ? "Time ran out and the defence could not be sent."
              : "The defence could not be sent."),
        );
        setPhase("failed");
      }
    },
    [attemptId, onComplete, payload, stopRecording],
  );

  /* ── The defence's own clock ── */
  useEffect(() => {
    if (phase !== "answering" || secondsLeft === null) return;
    if (secondsLeft <= 0) {
      void finish(true);
      return;
    }
    const id = window.setTimeout(() => setSecondsLeft((s) => (s === null ? null : s - 1)), 1000);
    return () => window.clearTimeout(id);
  }, [phase, secondsLeft, finish]);

  useEffect(() => () => {
    stopRecording();
    if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
  }, [stopRecording]);

  const question = questions[current];
  const answered = useMemo(
    () => questions.filter((q) => (answers[key(q)] || "").trim().length > 0).length,
    [questions, answers],
  );

  const beginRecording = useCallback(async () => {
    if (!question) return;
    setMicError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const recorder = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus" });
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) sendAudioChunk(ev.data);
      };
      recorderRef.current = recorder;
      startQuestion(key(question), question.question);
      recorder.start(1000);
      setRecording(true);
    } catch {
      // Denied, missing, or in use by something else. All three mean the
      // same thing here: type it instead.
      setMicError("No microphone — type your answer instead.");
      setRecording(false);
    }
  }, [question, sendAudioChunk, startQuestion]);

  const endRecording = useCallback(() => {
    stopRecording();
    endQuestion();
    setTranscribing(true);
    if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    timeoutRef.current = window.setTimeout(() => {
      setTranscribing(false);
      setMicError("Nothing was transcribed — check the text below.");
    }, TRANSCRIBE_TIMEOUT_MS);
  }, [endQuestion, stopRecording]);

  const skip = useCallback(async () => {
    stopRecording();
    try {
      await workspaceApi.skipDefence(attemptId);
    } catch {
      // Already recorded, already completed, or offline. Either way the
      // candidate asked to leave and holding them here achieves nothing.
    }
    onComplete(null);
  }, [attemptId, onComplete, stopRecording]);

  if (phase === "none") return null;

  if (phase === "loading" || phase === "grading") {
    return (
      <div
        className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4"
        data-testid="defence-busy"
      >
        <div className="w-full max-w-md rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-8 text-center shadow-[var(--shadow-lg)]">
          <Loader2 size={22} className="mx-auto mb-4 animate-spin text-[var(--accent)]" aria-hidden />
          <p className="text-sm text-[var(--text-secondary)]" role="status">
            {phase === "loading"
              ? "Reading your code and writing questions about it…"
              : "Checking your explanation against your code…"}
          </p>
        </div>
      </div>
    );
  }

  if (phase === "failed") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--background)] px-4">
        <div className="w-full max-w-md rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-8 text-center shadow-[var(--shadow-lg)]">
          <AlertTriangle size={22} className="mx-auto mb-4 text-[var(--warning)]" aria-hidden />
          <h2 className="text-base font-semibold text-[var(--text)]">
            The defence could not run
          </h2>
          <p className="mt-2 text-sm text-[var(--text-muted)]">{error}</p>
          {/* Your answers are already submitted and scored. Saying so is the
              point of this screen: the thing that failed is the part that
              does not affect what you are marked on. */}
          <p className="mt-2 text-xs text-[var(--text-muted)]">
            Your assessment answers were submitted and scored before this stage.
          </p>
          <Button className="mt-6 w-full" onClick={() => onComplete(null)}>
            Continue
          </Button>
        </div>
      </div>
    );
  }

  if (!question) return null;

  const value = answers[key(question)] || "";
  const last = current === questions.length - 1;

  return (
    <div className="min-h-screen bg-[var(--background)] px-4 py-10">
      <div className="mx-auto w-full max-w-2xl">
        <div className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-7 shadow-[var(--shadow-lg)]">
          <div className="mb-4 flex items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-[var(--text)]">
                Explain what you submitted
              </h1>
              <p className="mt-1 text-sm text-[var(--text-muted)]">
                Question {current + 1} of {questions.length} · {answered} answered
              </p>
            </div>
            {secondsLeft !== null && (
              <span
                role="timer"
                aria-live="off"
                aria-label={`${Math.max(0, Math.floor(secondsLeft / 60))} minutes remaining`}
                data-testid="defence-time"
                className={`tabular text-sm font-semibold ${
                  secondsLeft <= 60 ? "text-[var(--error)]" : "text-[var(--text-secondary)]"
                }`}
              >
                {Math.floor(secondsLeft / 60)}:
                {String(Math.max(0, secondsLeft % 60)).padStart(2, "0")}
              </span>
            )}
          </div>

          {/* Said once, at the top. Someone who thinks this is another graded
              coding round will answer it as one; someone who knows the
              questions came from their own code answers the question. */}
          <p className="mb-5 text-sm leading-relaxed text-[var(--text-secondary)]">
            These questions were written from the code you just submitted, and your
            answers are checked against that code. Using an assistant to write the
            code was allowed — this is where you account for it.
          </p>

          {usedFallback && (
            <p className="mb-4 rounded-[var(--radius-control)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text-muted)]">
              Some of these questions are general rather than written from your code.
            </p>
          )}

          <div className="mb-4 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] p-5">
            <Badge tone="accent">{FOCUS_LABELS[question.focus] || question.focus}</Badge>
            <p className="mt-3 text-base leading-relaxed text-[var(--text)]">
              {question.question}
            </p>
          </div>

          <div className="mb-2 flex flex-wrap items-center gap-3">
            {recording ? (
              <Button variant="secondary" onClick={endRecording} data-testid="defence-stop">
                <Square size={14} aria-hidden /> Stop recording
              </Button>
            ) : (
              <Button
                variant="secondary"
                onClick={beginRecording}
                disabled={!isConnected || transcribing}
                data-testid="defence-record"
              >
                <Mic size={14} aria-hidden /> {value ? "Record more" : "Record answer"}
              </Button>
            )}
            <span className="text-xs text-[var(--text-muted)]" aria-live="polite">
              {transcribing
                ? "Transcribing…"
                : recording
                  ? "Recording — speak your answer."
                  : !isConnected
                    ? "Speech is unavailable — type your answer."
                    : "Speak it or type it. Either is fine."}
            </span>
          </div>

          {micError && (
            <p className="mb-2 text-xs text-[var(--warning)]" role="status">
              {micError}
            </p>
          )}

          <Textarea
            rows={6}
            value={value}
            onChange={(e) =>
              setAnswers((prev) => ({ ...prev, [key(question)]: e.target.value }))
            }
            placeholder="Your answer…"
            aria-label="Your answer"
            data-testid="defence-answer"
            className="text-sm"
          />
          {/* The transcript is editable, and saying so removes the complaint
              that the microphone put words in their mouth. */}
          <p className="mt-1.5 text-xs text-[var(--text-muted)]">
            What is in this box is what gets graded — edit it freely.
          </p>

          {error && <p className="mt-3 text-sm text-[var(--error)]">{error}</p>}

          <div className="mt-6 flex items-center justify-between gap-3">
            <button
              onClick={skip}
              className="text-xs text-[var(--text-muted)] underline hover:text-[var(--text)]"
              data-testid="defence-skip"
            >
              Skip — the employer will see this was skipped
            </button>
            <div className="flex gap-2">
              {current > 0 && (
                <Button variant="ghost" onClick={() => setCurrent((i) => i - 1)}>
                  Back
                </Button>
              )}
              {last ? (
                <Button onClick={() => void finish()} data-testid="defence-finish">
                  Finish
                </Button>
              ) : (
                <Button onClick={() => setCurrent((i) => i + 1)} data-testid="defence-next">
                  Next question
                </Button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
