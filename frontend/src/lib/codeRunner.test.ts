/**
 * Browser code-runner tests.
 * Location: frontend/src/lib/codeRunner.test.ts
 *
 * Coding questions were hidden outright on the hosted tier, because Judge0
 * needs privileged Docker and no free no-card host allows it. Running CPython
 * in the candidate's own browser gets the question type back for free.
 *
 * What has to stay true for that to be safe, rather than merely clever:
 *
 *   * hidden tests NEVER reach the browser. They are the answer key. Shipping
 *     them would hand it over, and a client-side pass on them would mean
 *     nothing anyway. This is the one failure here with a security
 *     consequence, so the runner throws rather than filtering quietly -- a
 *     silent filter would let a caller believe hidden tests had been run;
 *   * every browser result is tagged `verified: false`, so no screen can
 *     present it as a grade;
 *   * a runaway loop is survivable. Terminating the worker is the only way to
 *     stop synchronous WebAssembly, which is the whole reason this runs off
 *     the main thread.
 *
 * Pyodide itself is not exercised here: downloading ~10 MB of CPython per
 * test run would make the suite unusable, and it is somebody else's
 * interpreter. The worker is stubbed and this file holds the contract around
 * it. The Python harness is covered by the backend's own executor tests,
 * which share its stdin/stdout convention.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  browserExecutionSupported,
  disposeRunner,
  runInBrowser,
  visibleTests,
  type RunnableTest,
} from "./codeRunner";

/** A stand-in for the Pyodide worker, driven by the test. */
class FakeWorker {
  static last: FakeWorker | null = null;
  static instances = 0;

  listeners: Record<string, ((e: any) => void)[]> = {};
  posted: any[] = [];
  terminated = false;
  /** What to reply with, or null to stay silent (simulating a hang). */
  reply: ((msg: any) => any) | null = null;

  constructor() {
    FakeWorker.last = this;
    FakeWorker.instances += 1;
  }

  addEventListener(type: string, fn: (e: any) => void) {
    (this.listeners[type] ||= []).push(fn);
  }

  removeEventListener(type: string, fn: (e: any) => void) {
    this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn);
  }

  postMessage(msg: any) {
    this.posted.push(msg);
    if (!this.reply) return;
    const response = this.reply(msg);
    if (response === undefined) return;
    queueMicrotask(() => this.emit("message", { data: response }));
  }

  terminate() {
    this.terminated = true;
  }

  emit(type: string, event: any) {
    for (const fn of this.listeners[type] || []) fn(event);
  }
}

const VISIBLE: RunnableTest[] = [
  { input: "5\n1 2 3 4 5", expected_output: "15", description: "Basic", is_hidden: false },
  { input: "0\n", expected_output: "0", description: "Empty", is_hidden: false },
];

const HIDDEN: RunnableTest = {
  input: "3\n-1 -2 -3",
  expected_output: "-6",
  description: "Negatives",
  is_hidden: true,
};

function okReply(msg: any, overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: msg.id,
    ok: true,
    elapsed: 0.42,
    outcomes: msg.tests.map((t: any) => ({
      test_case_index: t.index,
      description: t.description,
      is_hidden: false,
      passed: true,
      status: "passed",
      expected_output: t.expected_output,
      actual_output: t.expected_output,
      time: 0.01,
    })),
    ...overrides,
  };
}

beforeEach(() => {
  disposeRunner();
  FakeWorker.last = null;
  FakeWorker.instances = 0;
  vi.stubGlobal("Worker", FakeWorker as unknown as typeof Worker);
  vi.stubGlobal("WebAssembly", {});
});

afterEach(() => {
  disposeRunner();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("the hidden-test boundary", () => {
  it("refuses to run a hidden test in the browser", () => {
    // Loudly, not quietly. A silent filter would let a caller believe the
    // answer key had been checked when it had not.
    expect(() => runInBrowser("print(1)", [...VISIBLE, HIDDEN])).toThrow(/hidden tests/i);
  });

  it("refuses even when the hidden test is the only one", () => {
    expect(() => runInBrowser("print(1)", [HIDDEN])).toThrow(/hidden tests/i);
  });

  it("names the reason, so the mistake is fixable", () => {
    expect(() => runInBrowser("print(1)", [HIDDEN])).toThrow(/answer key/i);
  });

  it("sends nothing to the worker when it refuses", () => {
    try {
      runInBrowser("print(1)", [HIDDEN]);
    } catch {
      /* expected */
    }
    expect(FakeWorker.last).toBeNull();
  });

  it("visibleTests strips them for callers", () => {
    expect(visibleTests([...VISIBLE, HIDDEN])).toHaveLength(2);
    expect(visibleTests([...VISIBLE, HIDDEN]).every((t) => !t.is_hidden)).toBe(true);
  });

  it("visibleTests copes with a question that has no tests", () => {
    expect(visibleTests(undefined)).toEqual([]);
  });
});

describe("a successful run", () => {
  it("never claims to be verified", async () => {
    // The single most important field here. A candidate with devtools can
    // make this return anything, so no screen may present it as a grade.
    FakeWorker.last = null;
    const promise = runInBrowser("print(15)", VISIBLE);
    FakeWorker.last!.reply = null;
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[0]) });

    const result = await promise;
    expect(result.verified).toBe(false);
    expect(result.engine).toBe("browser");
  });

  it("summarises into the shape TestResults already renders", async () => {
    const promise = runInBrowser("print(15)", VISIBLE);
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[0]) });

    const result = await promise;
    expect(result.total_tests).toBe(2);
    expect(result.passed).toBe(2);
    expect(result.failed).toBe(0);
    expect(result.errors).toBe(0);
    expect(result.pass_rate).toBe(100);
    expect(result.all_passed).toBe(true);
  });

  it("counts a mix of pass, fail and error separately", async () => {
    const promise = runInBrowser("print(15)", [...VISIBLE, { ...VISIBLE[0], description: "Third" }]);
    const msg = FakeWorker.last!.posted[0];
    FakeWorker.last!.emit("message", {
      data: {
        id: msg.id,
        ok: true,
        elapsed: 1,
        outcomes: [
          { test_case_index: 0, description: "a", is_hidden: false, passed: true, status: "passed", expected_output: "x", actual_output: "x" },
          { test_case_index: 1, description: "b", is_hidden: false, passed: false, status: "wrong_answer", expected_output: "x", actual_output: "y" },
          { test_case_index: 2, description: "c", is_hidden: false, passed: false, status: "runtime_error", expected_output: "x", actual_output: "", error: "ZeroDivisionError" },
        ],
      },
    });

    const result = await promise;
    expect(result.passed).toBe(1);
    expect(result.failed).toBe(1);
    // A crash is an error, not a wrong answer -- they mean different things
    // to someone debugging.
    expect(result.errors).toBe(1);
    expect(result.all_passed).toBe(false);
  });

  it("reports no memory figure, rather than a fabricated zero", async () => {
    const promise = runInBrowser("print(15)", VISIBLE);
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[0]) });
    const result = await promise;
    // TestResults hides the Memory row for browser runs; this is the flag it
    // keys on. Showing "0.0 MB" would be a made-up measurement.
    expect(result.engine).toBe("browser");
    expect(result.max_memory).toBe(0);
  });

  it("passes only index, description, input and expected output to the worker", async () => {
    const promise = runInBrowser("print(15)", VISIBLE);
    const sent = FakeWorker.last!.posted[0];
    expect(sent.tests).toEqual([
      { index: 0, description: "Basic", input: "5\n1 2 3 4 5", expected_output: "15" },
      { index: 1, description: "Empty", input: "0\n", expected_output: "0" },
    ]);
    FakeWorker.last!.emit("message", { data: okReply(sent) });
    await promise;
  });

  it("ignores a stale reply from an earlier run", async () => {
    const promise = runInBrowser("print(15)", VISIBLE);
    const worker = FakeWorker.last!;
    // An earlier run answering late must not resolve this one with its
    // results -- that would show the previous attempt's output as this one's.
    worker.emit("message", { data: { id: "999", ok: true, outcomes: [], elapsed: 0 } });
    worker.emit("message", { data: okReply(worker.posted[0]) });
    const result = await promise;
    expect(result.total_tests).toBe(2);
  });
});

describe("when the candidate's code is broken", () => {
  it("reports a syntax error as a failed run, not a thrown exception", async () => {
    // Their mistake is not our crash. Throwing would surface as "Execution
    // failed" with no detail; this surfaces the interpreter's own message.
    const promise = runInBrowser("def f(:", VISIBLE);
    const msg = FakeWorker.last!.posted[0];
    FakeWorker.last!.emit("message", {
      data: { id: msg.id, ok: false, fatal: "SyntaxError: invalid syntax", elapsed: 0.1 },
    });

    const result = await promise;
    expect(result.all_passed).toBe(false);
    expect(result.errors).toBe(2);
    expect(result.test_results[0].error).toMatch(/SyntaxError/);
    expect(result.verified).toBe(false);
  });

  it("rejects when the worker itself fails to start", async () => {
    const promise = runInBrowser("print(1)", VISIBLE);
    const rejects = expect(promise).rejects.toThrow(/failed to fetch/);
    FakeWorker.last!.emit("error", { message: "failed to fetch pyodide.js" });
    await rejects;
  });

  it("destroys the worker after a startup failure", async () => {
    const promise = runInBrowser("print(1)", VISIBLE);
    const worker = FakeWorker.last!;
    const rejects = expect(promise).rejects.toThrow();
    worker.emit("error", { message: "boom" });
    await rejects;
    expect(worker.terminated).toBe(true);
  });
});

describe("a runaway loop", () => {
  it("gives up and says how long it waited", async () => {
    vi.useFakeTimers();
    const promise = runInBrowser("while True: pass", VISIBLE);
    FakeWorker.last!.reply = null; // never answers
    // The assertion is attached BEFORE the timers advance. A promise that
    // rejects with no handler attached, even for one tick, is reported by
    // Node as an unhandled rejection -- and vitest surfaces it inside
    // whichever test file happens to be running when it lands, which made
    // this look like an unrelated InterviewRoom failure on CI.
    const rejects = expect(promise).rejects.toThrow(/did not finish within/i);
    await vi.advanceTimersByTimeAsync(61_000);
    await rejects;
  });

  it("terminates the wedged worker rather than reusing it", async () => {
    vi.useFakeTimers();
    const promise = runInBrowser("while True: pass", VISIBLE);
    const worker = FakeWorker.last!;
    const rejects = expect(promise).rejects.toThrow();
    await vi.advanceTimersByTimeAsync(61_000);
    await rejects;
    // Terminating is the only way to stop synchronous WebAssembly. Reusing a
    // worker still spinning in candidate code would wedge every later run.
    expect(worker.terminated).toBe(true);

    vi.useRealTimers();
    const second = runInBrowser("print(1)", VISIBLE);
    expect(FakeWorker.instances).toBe(2);
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[0]) });
    await expect(second).resolves.toBeTruthy();
  });
});

describe("the warm interpreter", () => {
  it("reuses one worker across runs, rather than re-downloading CPython", async () => {
    const first = runInBrowser("print(1)", VISIBLE);
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[0]) });
    await first;

    const second = runInBrowser("print(2)", VISIBLE);
    expect(FakeWorker.instances).toBe(1);
    FakeWorker.last!.emit("message", { data: okReply(FakeWorker.last!.posted[1]) });
    await second;
  });

  it("disposeRunner releases the WASM heap", async () => {
    const run = runInBrowser("print(1)", VISIBLE);
    const worker = FakeWorker.last!;
    worker.emit("message", { data: okReply(worker.posted[0]) });
    await run;

    disposeRunner();
    expect(worker.terminated).toBe(true);
  });
});

describe("capability detection", () => {
  it("is true where Worker and WebAssembly exist", () => {
    expect(browserExecutionSupported()).toBe(true);
  });

  it("is false without WebAssembly", () => {
    vi.stubGlobal("WebAssembly", undefined);
    expect(browserExecutionSupported()).toBe(false);
  });

  it("rejects rather than throwing when unsupported", async () => {
    vi.stubGlobal("Worker", undefined);
    await expect(runInBrowser("print(1)", VISIBLE)).rejects.toThrow(/cannot run Python/i);
  });
});
