/**
 * Python execution in the browser, for practice coding questions.
 * Location: frontend/src/workers/pyodideRunner.worker.ts
 *
 * Why this exists
 * ---------------
 * Coding questions were hidden entirely on the hosted tier. Judge0 needs
 * privileged Docker, which no free no-card host allows, so /config reported
 * oa_questions:false and the landing page apologised for it in so many words.
 * A whole question type was missing from the product because of a hosting
 * constraint.
 *
 * Pyodide is CPython compiled to WebAssembly. It runs on the candidate's own
 * machine, so it costs the free tier nothing and needs no sandbox of ours --
 * the browser already is one. That is enough for practice, where the only
 * person a candidate could cheat is themselves.
 *
 * It is NOT enough for an employer assessment, and nothing here is used for
 * one. A candidate with devtools can make this worker return whatever they
 * like, so server-side grading remains the only thing an employer's score may
 * rest on. The split is enforced in lib/codeRunner.ts, which refuses to run
 * hidden tests here.
 *
 * The execution contract
 * ----------------------
 * stdin in, stdout out -- deliberately identical to what Judge0 does on the
 * self-hosted tier, so the same question, the same starter code and the same
 * test cases behave the same way on both. A test's `input` becomes the
 * program's stdin and its trimmed stdout is compared against
 * `expected_output`, using the same line-wise normalisation the server uses
 * (see CodeExecutor._outputs_match). Two engines that disagree about whether
 * an answer is right would be worse than having only one.
 *
 * Isolation notes
 * ---------------
 * A Worker, not the main thread, for two reasons. An infinite loop in
 * candidate code would otherwise freeze the tab with no way back; here the
 * parent terminates the worker, which is the only reliable timeout mechanism
 * JavaScript offers against synchronous WebAssembly. And a ~10 MB CPython
 * download plus interpreter startup on the main thread would jank the page.
 *
 * Pyodide's filesystem is a private in-memory MEMFS, and the network is only
 * reachable through JS bindings this worker never hands over, so candidate
 * code cannot read the page, the DOM, cookies or localStorage.
 */

/// <reference lib="webworker" />

// Pinned. An unpinned CDN URL means a Pyodide release can change how
// candidate code behaves overnight, and the CSP allows the whole jsDelivr
// host, so the pin is the only version control there is.
const PYODIDE_VERSION = "0.26.4";
const PYODIDE_INDEX = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

interface RunRequest {
  id: string;
  code: string;
  tests: { index: number; description: string; input: string; expected_output: string }[];
}

interface PyodideApi {
  runPython: (code: string) => unknown;
  globals: { set: (k: string, v: unknown) => void };
}

let pyodide: PyodideApi | null = null;

async function ensurePyodide(): Promise<PyodideApi> {
  if (pyodide) return pyodide;
  // pyodide.mjs via dynamic import, NOT pyodide.js via importScripts.
  //
  // Vite emits this file as a module worker, and module workers throw on
  // importScripts: "Module scripts don't support importScripts()". Every
  // unit test passed with the classic-script version because the worker was
  // stubbed; it only surfaced when the built bundle was loaded in a real
  // browser under the production CSP.
  //
  // @vite-ignore keeps the bundler from trying to resolve a CDN URL at build
  // time. The URL is a pinned literal, not user input.
  const { loadPyodide } = (await import(
    /* @vite-ignore */ `${PYODIDE_INDEX}pyodide.mjs`
  )) as { loadPyodide: (opts: { indexURL: string }) => Promise<PyodideApi> };
  pyodide = await loadPyodide({ indexURL: PYODIDE_INDEX });
  return pyodide;
}

/**
 * The harness, run inside Python.
 *
 * Each test re-executes the whole program with that test's stdin, exactly as
 * a fresh process would. A fresh namespace per test matters: module-level
 * state left behind by test 1 must not decide test 2, or a solution that only
 * works the second time looks correct.
 *
 * Output is returned raw. Comparison happens OUTSIDE Python, in the parent,
 * so the expected values never enter the interpreter and printing
 * "all tests passed" achieves nothing.
 */
const HARNESS = `
import json, sys, io, traceback, time

def __ia_run(user_code, payload):
    results = []
    try:
        compiled = compile(user_code, "<solution>", "exec")
    except SyntaxError:
        return json.dumps({
            "fatal": "".join(traceback.format_exception_only(*sys.exc_info()[:2])).strip(),
            "results": [],
        })

    real_stdin, real_stdout, real_stderr = sys.stdin, sys.stdout, sys.stderr
    for test in json.loads(payload):
        out = io.StringIO()
        err = io.StringIO()
        started = time.monotonic()
        try:
            sys.stdin = io.StringIO(test["input"])
            sys.stdout = out
            sys.stderr = err
            # A fresh namespace per test, so nothing carries over.
            exec(compiled, {"__name__": "__main__"})
            status, error = "ok", None
        except SystemExit:
            # sys.exit(0) at the end of a solution is normal, not a failure.
            status, error = "ok", None
        except BaseException:
            status = "error"
            error = "".join(traceback.format_exception_only(*sys.exc_info()[:2])).strip()
        finally:
            sys.stdin, sys.stdout, sys.stderr = real_stdin, real_stdout, real_stderr

        results.append({
            "index": test["index"],
            "status": status,
            "stdout": out.getvalue()[:10000],
            "stderr": err.getvalue()[:2000],
            "error": error,
            "time": round(time.monotonic() - started, 4),
        })
    return json.dumps({"fatal": None, "results": results})
`;

/**
 * The server's comparison, reimplemented exactly.
 *
 * CodeExecutor._outputs_match strips each line, drops blank ones and compares
 * the remaining lists. Anything looser here would pass work the real grader
 * fails; anything stricter would fail work it passes. Either way the
 * candidate learns the wrong thing.
 */
function outputsMatch(actual: string, expected: string): boolean {
  const normalise = (text: string) =>
    text
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
  const a = normalise(actual);
  const b = normalise(expected);
  return a.length === b.length && a.every((line, i) => line === b[i]);
}

/**
 * Is this a request we recognise?
 *
 * CodeQL flags this handler for having no origin check (js/missing-origin-check).
 * That rule is written for `window.addEventListener("message")`, where any
 * document can post to any other. A DEDICATED worker is not that: its only
 * message port belongs to the script that constructed it, obtaining a
 * reference requires same-origin script access, and `event.origin` is empty
 * by specification. There is no cross-origin sender to check against.
 *
 * So the alert is a false positive, but the shape check below is worth having
 * on its own terms. Without it a malformed message walks into Pyodide as
 * `undefined`, and the failure surfaces as an opaque interpreter error rather
 * than as the programming mistake it is.
 */
function isRunRequest(data: unknown): data is RunRequest {
  if (!data || typeof data !== "object") return false;
  const d = data as Partial<RunRequest>;
  return typeof d.id === "string" && typeof d.code === "string" && Array.isArray(d.tests);
}

self.onmessage = async (event: MessageEvent<RunRequest>) => {
  if (!isRunRequest(event.data)) {
    self.postMessage({
      id: (event.data as { id?: string })?.id ?? null,
      ok: false,
      fatal: "The runner received a message it did not understand.",
      elapsed: 0,
    });
    return;
  }

  const { id, code, tests } = event.data;
  const startedAt = performance.now();

  const fail = (fatal: string) =>
    self.postMessage({ id, ok: false, fatal, elapsed: (performance.now() - startedAt) / 1000 });

  try {
    const py = await ensurePyodide();
    py.runPython(HARNESS);
    py.globals.set("__ia_user_code", code);
    py.globals.set("__ia_payload", JSON.stringify(tests));
    const raw = py.runPython("__ia_run(__ia_user_code, __ia_payload)") as string;
    const parsed = JSON.parse(raw) as {
      fatal: string | null;
      results: {
        index: number;
        status: string;
        stdout: string;
        stderr: string;
        error: string | null;
        time: number;
      }[];
    };

    if (parsed.fatal) {
      fail(parsed.fatal);
      return;
    }

    const byIndex = new Map(parsed.results.map((r) => [r.index, r]));
    const outcomes = tests.map((test) => {
      const result = byIndex.get(test.index);
      if (!result) {
        return {
          test_case_index: test.index,
          description: test.description,
          is_hidden: false,
          passed: false,
          status: "error",
          expected_output: test.expected_output,
          actual_output: "",
          error: "The test did not run.",
        };
      }
      if (result.status === "error") {
        return {
          test_case_index: test.index,
          description: test.description,
          is_hidden: false,
          passed: false,
          status: "runtime_error",
          expected_output: test.expected_output,
          actual_output: result.stdout.trim(),
          error: result.error ?? (result.stderr.trim() || "Runtime error"),
          time: result.time,
        };
      }
      const actual = result.stdout.trim();
      const passed = outputsMatch(actual, test.expected_output);
      return {
        test_case_index: test.index,
        description: test.description,
        is_hidden: false,
        passed,
        status: passed ? "passed" : "wrong_answer",
        expected_output: test.expected_output,
        actual_output: actual,
        time: result.time,
      };
    });

    self.postMessage({
      id,
      ok: true,
      outcomes,
      elapsed: (performance.now() - startedAt) / 1000,
    });
  } catch (err) {
    fail(err instanceof Error ? err.message : String(err));
  }
};

export {};
