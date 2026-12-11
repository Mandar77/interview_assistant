/**
 * Running candidate code: in the browser for practice, on the server for real.
 * Location: frontend/src/lib/codeRunner.ts
 *
 * The rule this module exists to enforce
 * --------------------------------------
 * Browser execution is for PRACTICE ONLY. A candidate with devtools can make
 * the worker return whatever they like, so nothing an employer sees may rest
 * on it. Two consequences, both enforced below rather than left to callers to
 * remember:
 *
 *   * `runInBrowser` refuses any test marked hidden. Hidden tests are the
 *     answer key; shipping them to the client would hand it over, and a
 *     client-side pass on them would mean nothing anyway.
 *   * every result it produces is tagged `verified: false`, so the UI can say
 *     where the number came from instead of implying a grade.
 *
 * Why this unlocks anything
 * -------------------------
 * Coding questions used to be hidden outright on the hosted tier: Judge0 needs
 * privileged Docker, no free no-card host allows it, so /config reported
 * oa_questions:false and the landing page apologised. Pyodide is CPython in
 * WebAssembly running on the candidate's own machine, which costs the free
 * tier nothing. For self-practice that is not a workaround, it is the right
 * answer -- the only person who could cheat is the person practising.
 */

import type { AnswerPayload } from "../api/platform";

export interface RunnableTest {
  input: string;
  expected_output: string;
  description?: string;
  is_hidden?: boolean;
}

/** The shape TestResults renders, whichever engine produced it. */
export interface TestRunResult {
  total_tests: number;
  passed: number;
  failed: number;
  errors: number;
  pass_rate: number;
  total_time: number;
  max_memory: number;
  all_passed: boolean;
  test_results: {
    test_case_index: number;
    description: string;
    is_hidden: boolean;
    passed: boolean;
    status: string;
    expected_output: string;
    actual_output: string;
    error?: string;
    time?: number;
  }[];
  /** Where this came from, and whether anyone else should trust it. */
  engine: "browser" | "server";
  verified: boolean;
}

/**
 * Wall-clock budget for one Run, including interpreter start.
 *
 * Generous because the first run pays for a ~10 MB CPython download and
 * interpreter boot; later runs reuse the warm worker. Terminating the worker
 * is the only reliable way to stop a runaway loop -- there is no way to
 * interrupt synchronous WebAssembly from outside it -- which is precisely why
 * this runs in a worker and not on the main thread.
 */
const FIRST_RUN_TIMEOUT_MS = 60_000;
const WARM_RUN_TIMEOUT_MS = 15_000;

let worker: Worker | null = null;
let warmed = false;
let seq = 0;

function spawn(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL("../workers/pyodideRunner.worker.ts", import.meta.url), {
    type: "module",
  });
  return worker;
}

/** Drop the interpreter. Called on timeout, and worth calling when leaving. */
export function disposeRunner(): void {
  worker?.terminate();
  worker = null;
  warmed = false;
}

/**
 * Start downloading CPython before anyone presses Run.
 *
 * Called when a coding question first appears. Without it the first Run looks
 * broken for the better part of a minute, which on a timed question is not a
 * cosmetic problem.
 */
export function prewarmRunner(): void {
  if (worker) return;
  spawn();
}

export function browserExecutionSupported(): boolean {
  return typeof Worker !== "undefined" && typeof WebAssembly !== "undefined";
}

/**
 * Run visible tests in the browser.
 *
 * @throws if any supplied test is hidden -- see the module comment. That is a
 * programming error at the call site, not a runtime condition, so it fails
 * loudly rather than silently skipping them.
 */
export function runInBrowser(code: string, tests: RunnableTest[]): Promise<TestRunResult> {
  if (tests.some((t) => t.is_hidden)) {
    throw new Error(
      "Hidden tests cannot be run in the browser: that would ship the answer key to the candidate.",
    );
  }
  if (!browserExecutionSupported()) {
    return Promise.reject(new Error("This browser cannot run Python locally."));
  }

  const id = String(++seq);
  const w = spawn();
  const timeoutMs = warmed ? WARM_RUN_TIMEOUT_MS : FIRST_RUN_TIMEOUT_MS;

  return new Promise<TestRunResult>((resolve, reject) => {
    const timer = setTimeout(() => {
      cleanup();
      // The worker may be mid-infinite-loop and will never answer, so it is
      // destroyed rather than reused. The next run pays the cold start again,
      // which is the correct trade against a permanently wedged interpreter.
      disposeRunner();
      reject(new Error(`Your code did not finish within ${Math.round(timeoutMs / 1000)}s.`));
    }, timeoutMs);

    function cleanup() {
      clearTimeout(timer);
      w.removeEventListener("message", onMessage);
      w.removeEventListener("error", onError);
    }

    function onMessage(event: MessageEvent) {
      if (event.data?.id !== id) return; // a stale reply from an earlier run
      cleanup();
      warmed = true;

      if (!event.data.ok) {
        // A syntax error is the candidate's code failing, not the runner
        // failing, so it is reported as a failed run carrying the
        // interpreter's own message rather than thrown as an exception.
        resolve({
          total_tests: tests.length,
          passed: 0,
          failed: 0,
          errors: tests.length,
          pass_rate: 0,
          total_time: event.data.elapsed ?? 0,
          max_memory: 0,
          all_passed: false,
          engine: "browser",
          verified: false,
          test_results: tests.map((t, i) => ({
            test_case_index: i,
            description: t.description || `Test ${i + 1}`,
            is_hidden: false,
            passed: false,
            status: "error",
            expected_output: t.expected_output,
            actual_output: "",
            error: event.data.fatal,
          })),
        });
        return;
      }

      const outcomes = event.data.outcomes as TestRunResult["test_results"];
      const passed = outcomes.filter((o) => o.passed).length;
      const errors = outcomes.filter(
        (o) => o.status === "runtime_error" || o.status === "error",
      ).length;
      resolve({
        total_tests: outcomes.length,
        passed,
        failed: outcomes.length - passed - errors,
        errors,
        pass_rate: outcomes.length ? (passed / outcomes.length) * 100 : 0,
        total_time: event.data.elapsed ?? 0,
        // Browsers do not expose per-run memory, and inventing a number that
        // renders as "0.0 MB" is more honest than inventing a plausible one.
        max_memory: 0,
        all_passed: outcomes.length > 0 && passed === outcomes.length,
        engine: "browser",
        verified: false,
        test_results: outcomes,
      });
    }

    function onError(event: ErrorEvent) {
      cleanup();
      disposeRunner();
      reject(new Error(event.message || "The Python runner failed to start."));
    }

    w.addEventListener("message", onMessage);
    w.addEventListener("error", onError);
    w.postMessage({
      id,
      code,
      tests: tests.map((t, index) => ({
        index,
        description: t.description || `Test ${index + 1}`,
        input: t.input ?? "",
        expected_output: t.expected_output ?? "",
      })),
    });
  });
}

/** Tests safe to send to the browser: the visible ones. */
export function visibleTests(tests: RunnableTest[] | undefined): RunnableTest[] {
  return (tests ?? []).filter((t) => !t.is_hidden);
}

/** Convenience for callers assembling an answer payload after a browser run. */
export function codeAnswer(questionId: string, code: string, language: string): AnswerPayload {
  return { question_id: questionId, type: "coding", code, language };
}
