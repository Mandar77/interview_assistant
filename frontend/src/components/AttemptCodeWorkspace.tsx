/**
 * AttemptCodeWorkspace -- the coding half of an employer assessment.
 * Location: frontend/src/components/AttemptCodeWorkspace.tsx
 *
 * Why this exists
 * ---------------
 * The practice interview has had a real editor since the beginning: Monaco,
 * a Run button, Pyodide in a worker, a test panel. The employer assessment --
 * the paid-for artefact, the one a candidate is judged on -- had a
 * `<Textarea rows={8}>`. No highlighting, no running it, no feedback.
 *
 * That was not a missing feature so much as a disconnected one. The backend
 * already prepares everything this needs and has done for some time:
 * `_candidate_safe_assessment` deliberately strips the hidden test cases and
 * ships the visible ones, and `starter_code` rides along in the same payload.
 * `AttemptRunner` read neither. The AI-assisted starter template sends a
 * problem with starter code and two sample tests, and the candidate saw an
 * empty box.
 *
 * What is deliberately NOT here
 * -----------------------------
 * Server execution. The run below is Pyodide on the candidate's own machine
 * against the visible tests only, and it is labelled as such by TestResults.
 * Nothing an employer sees rests on it -- `runInBrowser` refuses hidden tests
 * outright and tags every result `verified: false`. The official score is
 * still computed server-side from the submitted code after the attempt ends.
 * So this is self-check, the same way a compiler is self-check, and framing
 * it as anything stronger would be a lie told to both sides.
 *
 * Paste blocking
 * --------------
 * `useProctoring` blocks copy/paste with listeners on `document`. Monaco
 * handles the clipboard inside its own hidden textarea, in the target phase,
 * which runs BEFORE anything bubbles to the document -- so dropping Monaco
 * into a proctored attempt would have quietly punched a hole straight through
 * a guardrail an author had switched on. The capture-phase handler below
 * closes it, and reports the attempt itself rather than letting the document
 * listener do it, because stopping propagation is the only way to be sure
 * Monaco never sees the event.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Play } from "lucide-react";

import CodeEditor from "./CodeEditor";
import TestResults from "./TestResults";
import {
  browserExecutionSupported,
  prewarmRunner,
  runInBrowser,
  visibleTests,
  type TestRunResult,
} from "../lib/codeRunner";
import type { AssessmentQuestion } from "../api/platform";

/** The one language the in-browser interpreter is. */
export const RUNNABLE_LANGUAGE = "python";

/**
 * Which language this question is written in.
 *
 * Python when the question says nothing, because that is what every question
 * authored before `starter_code` carried more than one key assumed, and what
 * the submission payload has always claimed.
 */
export function questionLanguage(question: Pick<AssessmentQuestion, "starter_code">): string {
  const keys = Object.keys(question.starter_code ?? {});
  if (keys.length === 0) return RUNNABLE_LANGUAGE;
  return keys.includes(RUNNABLE_LANGUAGE) ? RUNNABLE_LANGUAGE : keys[0];
}

/** The code a candidate starts from, before they have typed anything. */
export function starterFor(question: Pick<AssessmentQuestion, "starter_code">): string {
  return question.starter_code?.[questionLanguage(question)] ?? "";
}

interface Props {
  question: AssessmentQuestion;
  value: string;
  onChange: (code: string) => void;
  /** The assessment's `block_copy_paste`, enforced inside the editor. */
  blockCopyPaste?: boolean;
  /** Called when the editor swallowed a clipboard action, so it can be logged. */
  onClipboardBlocked?: (action: "copy" | "cut" | "paste") => void;
  /** Test only: skip the Monaco mount cost. */
  height?: string;
}

export default function AttemptCodeWorkspace({
  question,
  value,
  onChange,
  blockCopyPaste = false,
  onClipboardBlocked,
  height = "360px",
}: Props) {
  const language = useMemo(() => questionLanguage(question), [question]);
  const samples = useMemo(() => visibleTests(question.test_cases), [question.test_cases]);

  const [results, setResults] = useState<TestRunResult | null>(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState("");
  const guardRef = useRef<HTMLDivElement | null>(null);

  const supported = browserExecutionSupported();
  const runnable = supported && language === RUNNABLE_LANGUAGE && samples.length > 0;

  // Start downloading CPython as soon as a coding question is on screen.
  // The first run otherwise looks broken for the better part of a minute,
  // which on a timed assessment is not a cosmetic problem. Idempotent, so
  // several coding questions on one page share one interpreter -- which is
  // also why tearing it down belongs to AttemptRunner and not to this
  // component: one of these unmounting must not take the worker out from
  // under its siblings.
  useEffect(() => {
    if (runnable) prewarmRunner();
  }, [runnable]);

  // See the module comment: capture, cancel, stop, report. Anything less and
  // Monaco's own clipboard handling runs first.
  useEffect(() => {
    const node = guardRef.current;
    if (!node || !blockCopyPaste) return;
    const intercept = (action: "copy" | "cut" | "paste") => (event: Event) => {
      event.preventDefault();
      event.stopPropagation();
      onClipboardBlocked?.(action);
    };
    const onCopy = intercept("copy");
    const onCut = intercept("cut");
    const onPaste = intercept("paste");
    node.addEventListener("copy", onCopy, true);
    node.addEventListener("cut", onCut, true);
    node.addEventListener("paste", onPaste, true);
    return () => {
      node.removeEventListener("copy", onCopy, true);
      node.removeEventListener("cut", onCut, true);
      node.removeEventListener("paste", onPaste, true);
    };
  }, [blockCopyPaste, onClipboardBlocked]);

  const run = useCallback(
    async (code: string) => {
      setRunning(true);
      setRunError("");
      setResults(null);
      try {
        setResults(await runInBrowser(code, samples));
      } catch (e: unknown) {
        setRunError(e instanceof Error ? e.message : "Could not run your code.");
      } finally {
        setRunning(false);
      }
    },
    [samples],
  );

  return (
    <div className="space-y-4" data-testid="code-workspace">
      <div
        ref={guardRef}
        className="overflow-hidden rounded-[var(--radius-panel)] border border-[var(--border)]"
      >
        <CodeEditor
          language={language}
          initialCode={value}
          onChange={onChange}
          onRun={runnable ? run : undefined}
          height={height}
        />
      </div>

      {samples.length > 0 && (
        <div className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3">
          <p className="text-2xs font-medium uppercase tracking-wide text-[var(--text-muted)]">
            Sample tests
          </p>
          {/* The employer may also be running tests the candidate cannot see.
              Saying so is fairer than letting a green panel imply the whole
              grade, and it is true of every assessment with a hidden case. */}
          <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
            These are the cases you can see. The employer may score against more.
          </p>
          <div className="mt-2.5 space-y-2">
            {samples.map((t, i) => (
              <div key={i} className="grid gap-2 sm:grid-cols-2">
                <div>
                  <p className="mb-1 text-2xs uppercase tracking-wide text-[var(--text-muted)]">
                    {t.description || `Test ${i + 1}`} — input
                  </p>
                  <pre className="overflow-x-auto rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-secondary)]">
                    {t.input}
                  </pre>
                </div>
                <div>
                  <p className="mb-1 text-2xs uppercase tracking-wide text-[var(--text-muted)]">
                    Expected
                  </p>
                  <pre className="overflow-x-auto rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-secondary)]">
                    {t.expected_output}
                  </pre>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Why Run is absent, when it is. A missing button with no explanation
          reads as a broken page, and on a timed assessment that costs
          minutes of someone's attention. */}
      {!runnable && (
        <p
          className="flex items-start gap-2 text-xs leading-relaxed text-[var(--text-muted)]"
          data-testid="run-unavailable"
        >
          <AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden />
          {samples.length === 0
            ? "This question has no sample tests, so there is nothing to run against here. Your code is scored after you submit."
            : !supported
              ? "This browser cannot run code locally. Your code is still submitted and scored normally."
              : `Code can only be run in the browser for Python, and this question is in ${language}. Your code is still submitted and scored normally.`}
        </p>
      )}

      {runError && (
        <p className="flex items-start gap-2 text-xs text-[var(--error)]" role="alert">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden />
          {runError}
        </p>
      )}

      {runnable && (results || running) && (
        <TestResults results={results} loading={running} />
      )}

      {runnable && !results && !running && !runError && (
        <p className="flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
          <Play size={12} aria-hidden />
          Run your code against the sample tests before you submit. Results stay on
          your machine.
        </p>
      )}
    </div>
  );
}
