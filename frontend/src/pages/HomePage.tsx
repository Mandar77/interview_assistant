/**
 * HomePage — landing + mock interview configuration.
 * Location: frontend/src/pages/HomePage.tsx
 *
 * Public entry. A focused configurator on a quiet canvas with a subtle grid
 * hero. Anonymous flow (no auth required); links into the platform for accounts.
 */

import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  BrainCircuit,
  Check,
  LayoutGrid,
  MessagesSquare,
  Sparkles,
  Terminal,
} from "lucide-react";
import { Button, Textarea } from "../ui";
import { BrandMark } from "../ui/AppShell";
import ThemeToggle from "../theme/ThemeToggle";
import { useAuth } from "../auth/AuthContext";
import { countSessions } from "../lib/practiceHistory";
import { getRuntimeConfig, type RuntimeConfig } from "../api/config";

const INTERVIEW_TYPES = [
  { value: "technical", label: "Technical", icon: BrainCircuit },
  { value: "system_design", label: "System Design", icon: LayoutGrid },
  { value: "behavioral", label: "Behavioral", icon: MessagesSquare },
  { value: "oa", label: "Coding (OA)", icon: Terminal },
] as const;

/*
  What the engine actually measures. Each row is a real evaluation engine from
  the backend with the range it reports. The three icon cards this replaces
  said "AI evaluation" and "Detailed feedback", which told a candidate nothing
  about what would be judged.
*/
const MEASURES = [
  { engine: "Technical correctness", signal: "Relevance-gated accuracy", range: "0–100", critical: true },
  { engine: "Language quality", signal: "Grammar, clarity, concision", range: "0–100", critical: false },
  { engine: "Speech delivery", signal: "Pace, fillers, pause control", range: "0–100", critical: false },
  { engine: "Body language", signal: "Eye contact, posture, gestures", range: "0–100", critical: false },
  { engine: "Time management", signal: "Use of the allotted time", range: "0–100", critical: false },
];

export default function HomePage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();
  const [jobDescription, setJobDescription] = useState("");
  const [interviewType, setInterviewType] = useState("technical");
  const [difficulty, setDifficulty] = useState("medium");
  const [numQuestions, setNumQuestions] = useState(3);
  const [mySessions, setMySessions] = useState(0);
  const [runtime, setRuntime] = useState<RuntimeConfig | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // A failed interview start sends the user back here. Restore what they typed
  // and say why it failed — retyping a long job description because the model
  // provider was briefly slow is the kind of thing that loses a user for good.
  useEffect(() => {
    const incoming = location.state as
      | {
          restore?: {
            jobDescription?: string;
            interviewType?: string;
            difficulty?: string;
            numQuestions?: number;
          };
          error?: string;
          /** Something finished elsewhere and has nowhere else to be said. */
          notice?: string;
        }
      | null;
    if (!incoming) return;

    if (incoming.restore?.jobDescription) setJobDescription(incoming.restore.jobDescription);
    if (incoming.restore?.interviewType) setInterviewType(incoming.restore.interviewType);
    if (incoming.restore?.difficulty) setDifficulty(incoming.restore.difficulty);
    if (incoming.restore?.numQuestions) setNumQuestions(incoming.restore.numQuestions);
    if (incoming.error) setStartError(incoming.error);
    if (incoming.notice) setNotice(incoming.notice);

    // Clear the history entry so a refresh doesn't resurrect the banner.
    navigate(".", { replace: true, state: null });
  }, [location.state, navigate]);

  // The same build serves both deployment tiers, so which interview types are
  // offered depends on what this backend can actually run. The hosted tier has
  // no code execution, and a coding question whose submission cannot be run is
  // worse than no coding option at all.
  useEffect(() => {
    let cancelled = false;
    getRuntimeConfig().then((cfg) => {
      if (cancelled) return;
      setRuntime(cfg);
      // If OA was pre-selected but is unavailable here, fall back.
      if (!cfg.features.oa_questions) {
        setInterviewType((current) => (current === "oa" ? "technical" : current));
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const availableTypes = INTERVIEW_TYPES.filter(
    (t) => t.value !== "oa" || runtime?.features.oa_questions !== false
  );

  // Only surface practice history to a logged-in user, scoped to THEIR bucket.
  // Anonymous visitors see no history (and no misleading "welcome back").
  useEffect(() => {
    let cancelled = false;
    countSessions(user?.id).then((n) => {
      if (!cancelled) setMySessions(n);
    });
    return () => {
      cancelled = true;
    };
  }, [user]);

  const getDurationPerQuestion = () =>
    difficulty === "easy" ? 5 : difficulty === "hard" ? 9 : 7;
  const totalDuration = numQuestions * getDurationPerQuestion();

  const handleStartInterview = () => {
    if (!jobDescription.trim()) return;
    setStartError(null);
    navigate("/interview", {
      state: { jobDescription, interviewType, difficulty, numQuestions },
    });
  };

  return (
    <div className="relative min-h-screen overflow-hidden bg-[var(--background)]">
      {/* Hero backdrop */}
      <div className="bg-grid pointer-events-none absolute inset-x-0 top-0 h-[520px] opacity-70" />

      {/* Top bar */}
      <header className="relative z-10 mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
        <div className="flex items-center gap-2.5">
          <BrandMark size={26} />
          {/* The wordmark wrapped to two lines at 375px: mark, toggle and two
              CTAs leave it under 90px of room.
              `sr-only` rather than `hidden` below sm -- display:none would take
              the product name out of the accessibility tree as well, leaving
              the logo nameless on a phone. sr-only is out of flow, so the flex
              gap does not reserve space for it either. */}
          <span className="sr-only whitespace-nowrap text-base font-semibold tracking-tight text-[var(--text)] sm:not-sr-only">
            Interview Assistant
          </span>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <Button variant="ghost" size="sm" onClick={() => navigate("/login")}>
            Log in
          </Button>
          <Button size="sm" onClick={() => navigate("/signup")} rightIcon={<ArrowRight size={15} />}>
            Get started
          </Button>
        </div>
      </header>

      <main className="relative z-10 mx-auto max-w-6xl px-6 pb-24">
        {/* Hero copy */}
        {/*
          Asymmetric and left-aligned. What this replaces was the centred
          eyebrow / headline / subcopy stack with an accent-coloured last word
          in a gradient — the exact template this refactor set out to remove,
          and gradient headline text is banned outright.
        */}
        <section className="grid gap-10 pt-14 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:items-end lg:gap-16">
          <div className="stagger">
            <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--border)] bg-[var(--surface)] px-3 py-1 text-2xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
              <Sparkles size={12} className="text-[var(--accent)]" aria-hidden />
              Multi-modal assessment
            </span>
            {/* Weight 200 against 600 is the contrast the direction depends on. */}
            <h1 className="mt-5 text-3xl text-[var(--text)]">
              Interview practice that
              <br />
              <span className="font-semibold">measures what matters.</span>
            </h1>
            <p className="measure mt-5 text-md leading-relaxed text-[var(--text-secondary)]">
              Paste a job description and we generate questions grounded in its actual systems and
              scale. Answers are scored on five independent engines — never averaged into one
              flattering number.
            </p>
          </div>

          {/* The readout. Naming the engines up front is the product claim. */}
          <div className="rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-sm)] animate-fade-in">
            <div className="flex items-baseline justify-between border-b border-[var(--border)] px-5 py-3">
              <h2 className="text-2xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                Evaluation engines
              </h2>
              <span className="tabular text-2xs text-[var(--text-muted)]">0–100</span>
            </div>
            <ul className="divide-y divide-[var(--border)]">
              {MEASURES.map((m) => (
                <li key={m.engine} className="flex items-center justify-between gap-4 px-5 py-2.5">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-[var(--text)]">{m.engine}</p>
                    <p className="truncate text-xs text-[var(--text-muted)]">{m.signal}</p>
                  </div>
                  {m.critical ? (
                    <span className="shrink-0 rounded-[var(--radius-pill)] bg-[var(--accent-soft)] px-2 py-0.5 text-2xs font-medium uppercase tracking-wide text-[var(--accent-on-soft)]">
                      Critical
                    </span>
                  ) : (
                    <span className="tabular shrink-0 text-xs text-[var(--text-muted)]">{m.range}</span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Returning user — only for a signed-in user with their own history */}
        {user && mySessions > 0 && (
          <div className="mx-auto mt-8 max-w-2xl animate-fade-in">
            <button
              onClick={() => navigate("/progress")}
              className="flex w-full items-center justify-between rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] px-5 py-3.5 text-left shadow-[var(--shadow-sm)] transition-[background-color,border-color,color,box-shadow,transform] hover:border-[var(--border-strong)] hover:shadow-[var(--shadow-md)]"
            >
              <div>
                <p className="text-sm font-medium text-[var(--text)]">Welcome back, {user.username}</p>
                <p className="text-sm text-[var(--text-muted)]">
                  You've completed {mySessions} practice session{mySessions > 1 ? "s" : ""}
                </p>
              </div>
              <span className="flex items-center gap-1.5 text-sm font-medium text-[var(--accent)]">
                View progress <ArrowRight size={15} />
              </span>
            </button>
          </div>
        )}

        {/* Configurator */}
        <section className="mx-auto mt-10 max-w-2xl rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] p-7 shadow-[var(--shadow-lg)] animate-scale-in">
          <h2 className="text-xl font-semibold tracking-tight text-[var(--text)]">
            Configure your interview
          </h2>
          <p className="mt-1 text-sm text-[var(--text-muted)]">
            We'll extract the skills and generate matching questions.
          </p>

          {/*
              Deleting an account ends on this page, because the page the
              person was on no longer has an account to show. Without this
              the most consequential action in the product finishes by
              silently swapping in a marketing page, which reads like the
              click did nothing.
          */}
          {notice && (
            <div
              role="status"
              className="mt-4 flex items-start gap-2.5 rounded-[var(--radius-panel)] border border-[var(--success)] bg-[var(--success-soft)] px-4 py-3"
            >
              <Check size={15} className="mt-0.5 shrink-0 text-[var(--success)]" aria-hidden />
              <p className="text-sm text-[var(--text-secondary)]">{notice}</p>
            </div>
          )}

          {startError && (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2.5 rounded-[var(--radius-panel)] border border-[var(--warning)] bg-[var(--warning-soft)] px-4 py-3"
            >
              <AlertTriangle size={15} className="mt-0.5 shrink-0 text-[var(--warning)]" aria-hidden />
              <div className="min-w-0">
                <p className="text-sm font-medium text-[var(--warning)]">Couldn't start that interview</p>
                <p className="mt-0.5 text-sm text-[var(--text-secondary)]">{startError}</p>
              </div>
            </div>
          )}

          {/* JD */}
          <div className="mt-6">
            <label className="mb-1.5 block text-sm font-medium text-[var(--text-secondary)]">
              Job description
            </label>
            <Textarea
              rows={5}
              value={jobDescription}
              onChange={(e) => setJobDescription(e.target.value)}
              placeholder="Paste the role description… e.g. Senior Python engineer with FastAPI, PostgreSQL, AWS, and strong system-design skills."
              className="font-mono text-sm"
            />
          </div>

          {/* Type */}
          <div className="mt-6">
            <label className="mb-2 block text-sm font-medium text-[var(--text-secondary)]">
              Interview type
            </label>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {availableTypes.map((t) => {
                const active = interviewType === t.value;
                const Icon = t.icon;
                return (
                  <button
                    key={t.value}
                    onClick={() => setInterviewType(t.value)}
                    className={`flex flex-col items-center gap-2 rounded-[var(--radius-panel)] border px-3 py-4 transition-[background-color,border-color,color,box-shadow,transform] ${
                      active
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-on-soft)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text)]"
                    }`}
                  >
                    <Icon size={20} strokeWidth={1.75} />
                    <span className="text-sm font-medium">{t.label}</span>
                  </button>
                );
              })}
            </div>
            {/* Coding questions used to be hidden here entirely, with an
                apology, because the hosted tier has no sandbox. They now run
                Python in the browser instead. Saying where the code runs is
                still worth the line: it sets the expectation that this is
                practice feedback, and that the language choice is narrower
                than it would be with a server behind it. */}
            {runtime && !runtime.features.code_execution && runtime.features.oa_questions && (
              <p className="mt-2 text-xs text-[var(--text-muted)]">
                Coding questions run Python in your browser, so nothing you write leaves
                your machine. The self-hosted build adds the other languages and
                server-verified results.
              </p>
            )}
            {runtime && !runtime.features.oa_questions && (
              <p className="mt-2 text-xs text-[var(--text-muted)]">
                Coding questions need a code-execution backend, which this deployment
                doesn't have. They're available on the self-hosted build.
              </p>
            )}
          </div>

          {/* Difficulty + count */}
          <div className="mt-6 grid gap-6 sm:grid-cols-2">
            <div>
              <label className="mb-2 block text-sm font-medium text-[var(--text-secondary)]">
                Difficulty
              </label>
              <div className="flex gap-1 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] p-1">
                {["easy", "medium", "hard"].map((level) => (
                  <button
                    key={level}
                    onClick={() => setDifficulty(level)}
                    className={`flex-1 rounded-[var(--radius-control)] py-1.5 text-sm font-medium capitalize transition-[background-color,border-color,color,box-shadow,transform] ${
                      difficulty === level
                        ? "bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-sm)]"
                        : "text-[var(--text-muted)] hover:text-[var(--text)]"
                    }`}
                  >
                    {level}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-2 flex items-center justify-between">
                {/* htmlFor/id: there was a <label> here but nothing tied it to
                    the input, so the slider announced only its value -- "3" --
                    with no indication of what it controls. Lighthouse caught
                    it; the axe tests cover the UI primitives and this is a raw
                    input on a page. */}
                <label
                  htmlFor="num-questions"
                  className="text-sm font-medium text-[var(--text-secondary)]"
                >
                  Questions
                </label>
                <span className="font-mono text-sm font-semibold text-[var(--accent)]">{numQuestions}</span>
              </div>
              <input
                id="num-questions"
                type="range"
                min={1}
                max={5}
                value={numQuestions}
                onChange={(e) => setNumQuestions(Number(e.target.value))}
                // A range reads as a bare number to a screen reader. aria-valuetext
                // gives it the words the sighted labels below already provide.
                aria-valuetext={`${numQuestions} question${numQuestions === 1 ? "" : "s"}`}
                className="mt-2.5 w-full cursor-pointer accent-[var(--accent)]"
              />
              <div className="mt-1.5 flex justify-between text-2xs text-[var(--text-muted)]">
                <span>Quick</span>
                <span>Standard</span>
                <span>Deep</span>
              </div>
            </div>
          </div>

          <div className="mt-7">
            <Button
              size="lg"
              className="w-full"
              onClick={handleStartInterview}
              disabled={!jobDescription.trim()}
              rightIcon={<ArrowRight size={17} />}
            >
              Start practice interview
            </Button>
            <p className="mt-3 text-center text-sm text-[var(--text-muted)]">
              ≈ {totalDuration} min · {numQuestions} question{numQuestions > 1 ? "s" : ""} ·{" "}
              {getDurationPerQuestion()} min each
            </p>
          </div>
        </section>

        {/*
          The footer used to claim "Built with ... Ollama", which is only true
          of the self-hosted build — this deployment runs a hosted model.
          Naming a stack at all invites being checked, so it now states only
          what the page itself can back up.
        */}
        <footer className="mt-24 flex flex-col gap-2 border-t border-[var(--border)] pt-6 text-sm text-[var(--text-muted)] sm:flex-row sm:items-center sm:justify-between">
          <span>© 2026 Interview Assistant</span>
          <span className="flex items-center gap-4">
            <Link className="hover:text-[var(--text)]" to="/privacy">
              Privacy
            </Link>
            <Link className="hover:text-[var(--text)]" to="/terms">
              Terms
            </Link>
          </span>
          <span className="tabular text-xs">Five engines · 0–100 · no combined score</span>
        </footer>
      </main>
    </div>
  );
}
