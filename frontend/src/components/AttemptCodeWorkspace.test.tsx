/**
 * AttemptCodeWorkspace tests.
 * Location: frontend/src/components/AttemptCodeWorkspace.test.tsx
 *
 * Two things here are worth more than the rest.
 *
 * The clipboard cases, because this component is the reason a proctored
 * assessment can have a code editor at all. `useProctoring` cancels paste on
 * `document`; Monaco reads the clipboard in its own element, in the target
 * phase, which happens first. Dropping an editor in without the capture-phase
 * guard would have left `block_copy_paste` switched on in the builder, shown
 * as enforced in the UI, and not enforced. So the assertions below are not
 * "the handler was called" -- they are "the event never got past this node".
 *
 * And the unavailable cases, because a Run button that is simply absent reads
 * as a broken page, and on a timed assessment that costs real minutes.
 */
import { useEffect, useRef } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AttemptCodeWorkspace, { questionLanguage, starterFor } from "./AttemptCodeWorkspace";
import type { AssessmentQuestion } from "../api/platform";

const runInBrowser = vi.fn();
const prewarmRunner = vi.fn();
const browserExecutionSupported = vi.fn(() => true);

vi.mock("../lib/codeRunner", async () => {
  const actual = await vi.importActual<typeof import("../lib/codeRunner")>("../lib/codeRunner");
  return {
    ...actual,
    runInBrowser: (...a: unknown[]) => runInBrowser(...a),
    prewarmRunner: () => prewarmRunner(),
    browserExecutionSupported: () => browserExecutionSupported(),
  };
});

// Stand-in for Monaco: same contract, no canvas. `onRun` is surfaced as a
// button so the run path can be exercised; its absence is itself meaningful,
// because that is how a candidate learns there is nothing to run against.
//
// It also models the one Monaco behaviour this component exists to work
// around: a clipboard listener on the editor's own element, in the target
// phase. Without it the capture flag on the guard is untestable -- a
// bubble-phase guard cancels the event and stops it just as thoroughly, so
// every assertion still passes while the real editor has already taken the
// paste. The spy below is what makes capture-vs-bubble observable.
const editorSawClipboard = vi.fn();

vi.mock("./CodeEditor", () => ({
  default: ({
    language,
    initialCode,
    onChange,
    onRun,
  }: {
    language: string;
    initialCode?: string;
    onChange?: (c: string) => void;
    onRun?: (c: string) => void;
  }) => {
    const ref = useRef<HTMLTextAreaElement | null>(null);
    useEffect(() => {
      const node = ref.current;
      if (!node) return;
      const seen = (e: Event) => editorSawClipboard(e.type);
      for (const kind of ["copy", "cut", "paste"]) node.addEventListener(kind, seen);
      return () => {
        for (const kind of ["copy", "cut", "paste"]) node.removeEventListener(kind, seen);
      };
    }, []);
    return (
      <div>
        <span data-testid="editor-language">{language}</span>
        <textarea
          ref={ref}
          data-testid="code-editor"
          value={initialCode ?? ""}
          onChange={(e) => onChange?.(e.target.value)}
        />
        {onRun && <button onClick={() => onRun(initialCode ?? "")}>Run</button>}
      </div>
    );
  },
}));

function question(over: Partial<AssessmentQuestion> = {}): AssessmentQuestion {
  return {
    id: "q1",
    type: "coding",
    prompt: "Two sum.",
    expected_duration_mins: 20,
    scoring_mode: "manual",
    max_score: 10,
    skill_tags: [],
    evaluation_criteria: [],
    starter_code: { python: "def two_sum(nums, target):\n    pass\n" },
    test_cases: [
      { input: "4\n2 7 11 15\n9", expected_output: "0 1", description: "Example", is_hidden: false },
      { input: "2\n3 3\n6", expected_output: "0 1", description: "Duplicates", is_hidden: true },
    ],
    ...over,
  };
}

const PASSING = {
  total_tests: 1,
  passed: 1,
  failed: 0,
  errors: 0,
  pass_rate: 100,
  total_time: 0.4,
  max_memory: 0,
  all_passed: true,
  engine: "browser" as const,
  verified: false,
  test_results: [
    {
      test_case_index: 0,
      description: "Example",
      is_hidden: false,
      passed: true,
      status: "passed",
      expected_output: "0 1",
      actual_output: "0 1",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  browserExecutionSupported.mockReturnValue(true);
});

describe("which language the question is in", () => {
  it("is python when the question ships no starter code", () => {
    expect(questionLanguage({ starter_code: undefined })).toBe("python");
    expect(starterFor({ starter_code: undefined })).toBe("");
  });

  it("prefers python when the question ships several", () => {
    const q = { starter_code: { java: "class S {}", python: "def s(): ..." } };
    expect(questionLanguage(q)).toBe("python");
    expect(starterFor(q)).toBe("def s(): ...");
  });

  it("falls back to whatever the question does ship", () => {
    const q = { starter_code: { java: "class S {}" } };
    expect(questionLanguage(q)).toBe("java");
    expect(starterFor(q)).toBe("class S {}");
  });
});

describe("the sample tests the backend was already sending", () => {
  it("shows the visible ones and never the hidden one", () => {
    render(<AttemptCodeWorkspace question={question()} value="" onChange={vi.fn()} />);
    expect(screen.getByText(/Example — input/)).toBeInTheDocument();
    expect(screen.queryByText(/Duplicates — input/)).not.toBeInTheDocument();
    // The hidden case's input must not reach the page by any route.
    expect(screen.queryByText("2\n3 3\n6")).not.toBeInTheDocument();
  });

  it("says the employer may score against more than these", () => {
    render(<AttemptCodeWorkspace question={question()} value="" onChange={vi.fn()} />);
    expect(screen.getByText(/employer may score against more/i)).toBeInTheDocument();
  });
});

describe("running the visible tests", () => {
  it("runs them in the browser and shows the result", async () => {
    runInBrowser.mockResolvedValue(PASSING);
    const user = userEvent.setup();
    render(<AttemptCodeWorkspace question={question()} value="print(1)" onChange={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: "Run" }));

    await screen.findByText("Test results");
    // Only the visible case was handed to the runner -- the hidden one is the
    // answer key, and runInBrowser would throw if it ever arrived.
    expect(runInBrowser).toHaveBeenCalledWith("print(1)", [
      expect.objectContaining({ description: "Example", is_hidden: false }),
    ]);
  });

  it("reports a runner failure to the candidate instead of swallowing it", async () => {
    runInBrowser.mockRejectedValue(new Error("Your code did not finish within 15s."));
    const user = userEvent.setup();
    render(<AttemptCodeWorkspace question={question()} value="while True: pass" onChange={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: "Run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("did not finish within 15s");
  });

  it("starts the interpreter downloading before anyone presses Run", () => {
    render(<AttemptCodeWorkspace question={question()} value="" onChange={vi.fn()} />);
    expect(prewarmRunner).toHaveBeenCalled();
  });
});

describe("when there is nothing to run", () => {
  it("explains a question with no sample tests, and offers no Run", () => {
    render(
      <AttemptCodeWorkspace question={question({ test_cases: [] })} value="" onChange={vi.fn()} />,
    );
    expect(screen.getByTestId("run-unavailable")).toHaveTextContent(/no sample tests/i);
    expect(screen.queryByRole("button", { name: "Run" })).not.toBeInTheDocument();
    expect(prewarmRunner).not.toHaveBeenCalled();
  });

  it("explains a question the browser interpreter cannot run", () => {
    render(
      <AttemptCodeWorkspace
        question={question({ starter_code: { java: "class S {}" } })}
        value=""
        onChange={vi.fn()}
      />,
    );
    expect(screen.getByTestId("run-unavailable")).toHaveTextContent(/only.*Python.*java/i);
    expect(screen.getByTestId("editor-language")).toHaveTextContent("java");
  });

  it("explains a browser that cannot run code locally", () => {
    browserExecutionSupported.mockReturnValue(false);
    render(<AttemptCodeWorkspace question={question()} value="" onChange={vi.fn()} />);
    expect(screen.getByTestId("run-unavailable")).toHaveTextContent(/cannot run code locally/i);
  });

  it("still says the work is submitted and scored", () => {
    render(
      <AttemptCodeWorkspace question={question({ test_cases: [] })} value="" onChange={vi.fn()} />,
    );
    expect(screen.getByTestId("run-unavailable")).toHaveTextContent(/scored after you submit/i);
  });
});

describe("the clipboard guard", () => {
  /** Fire a cancelable clipboard event at the editor, watching the document. */
  function clipboard(kind: "copy" | "cut" | "paste") {
    const seenAtDocument = vi.fn();
    document.addEventListener(kind, seenAtDocument);
    const event = new Event(kind, { bubbles: true, cancelable: true });
    screen.getByTestId("code-editor").dispatchEvent(event);
    document.removeEventListener(kind, seenAtDocument);
    return { event, seenAtDocument };
  }

  it.each(["copy", "cut", "paste"] as const)(
    "cancels %s inside the editor before anything else can handle it",
    (kind) => {
      const blocked = vi.fn();
      render(
        <AttemptCodeWorkspace
          question={question()}
          value=""
          onChange={vi.fn()}
          blockCopyPaste
          onClipboardBlocked={blocked}
        />,
      );

      const { event, seenAtDocument } = clipboard(kind);

      expect(event.defaultPrevented).toBe(true);
      // The whole point of the capture phase. A bubble-phase guard would
      // satisfy both lines above and still lose, because the editor handles
      // the clipboard in the target phase -- before anything bubbles.
      expect(editorSawClipboard).not.toHaveBeenCalled();
      // And the document listener useProctoring installs never fires either,
      // which is why this component has to report the attempt itself.
      expect(seenAtDocument).not.toHaveBeenCalled();
      expect(blocked).toHaveBeenCalledWith(kind);
    },
  );

  it.each(["copy", "cut", "paste"] as const)(
    "leaves %s alone when the assessment does not block it",
    (kind) => {
      const blocked = vi.fn();
      render(
        <AttemptCodeWorkspace
          question={question()}
          value=""
          onChange={vi.fn()}
          onClipboardBlocked={blocked}
        />,
      );

      const { event, seenAtDocument } = clipboard(kind);

      expect(event.defaultPrevented).toBe(false);
      expect(editorSawClipboard).toHaveBeenCalledWith(kind);
      expect(seenAtDocument).toHaveBeenCalled();
      expect(blocked).not.toHaveBeenCalled();
    },
  );
});

describe("the editor itself", () => {
  it("is seeded with the candidate's current answer", () => {
    render(<AttemptCodeWorkspace question={question()} value="my work" onChange={vi.fn()} />);
    expect(screen.getByTestId("code-editor")).toHaveValue("my work");
  });

  it("reports every change up, so autosave and submit see it", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<AttemptCodeWorkspace question={question()} value="" onChange={onChange} />);
    await user.type(screen.getByTestId("code-editor"), "x");
    await waitFor(() => expect(onChange).toHaveBeenCalledWith("x"));
  });
});
