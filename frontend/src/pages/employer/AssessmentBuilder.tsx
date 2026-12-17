/**
 * AssessmentBuilder — configure one assessment.
 * Location: frontend/src/pages/employer/AssessmentBuilder.tsx
 *
 * Two-column builder: sections (JD auto-gen + manual MCQ) on the left, a sticky
 * settings rail (proctoring permissions + assignment) on the right. Sticky
 * toolbar carries publish / save-as-template. Fully themed.
 */

import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Archive, ArrowLeft, Library, Plus, Save, Sparkles, Trash2, Upload } from "lucide-react";
import {
  assessmentApi,
  type Assessment,
  type AssessmentPermissions,
  type AssessmentQuestion,
  type Assignment,
} from "../../api/platform";
import {
  Badge,
  Button,
  Card,
  Input,
  Label,
  PageLoader,
  SectionTitle,
  Select,
  Textarea,
} from "../../ui";
import QuestionBank from "./QuestionBank";
import ThemeToggle from "../../theme/ThemeToggle";

const PERMISSION_LABELS: { key: keyof AssessmentPermissions; label: string; hint: string }[] = [
  { key: "require_mic", label: "Microphone", hint: "Record spoken answers" },
  { key: "require_camera", label: "Camera", hint: "Body-language signals" },
  // Honest hint. This asks the browser for screen access and nothing
  // records or scores the result -- ScreenCaptureManager exists but is
  // mounted only in the practice interview, where it feeds diagram analysis.
  // It used to claim "Capture the workspace", which is what an author read
  // before turning it on and believing the attempt was watched.
  {
    key: "require_screen_share",
    label: "Screen share",
    hint: "Prompts for screen access — nothing is recorded yet",
  },
  { key: "force_fullscreen", label: "Force fullscreen", hint: "Detect exits" },
  { key: "block_tab_switch", label: "Block tab switching", hint: "Flag focus loss" },
  { key: "block_copy_paste", label: "Block copy / paste", hint: "Prevent pasting" },
  { key: "watermark", label: "Watermark overlay", hint: "Candidate id + time" },
];

const uid = () => Math.random().toString(36).slice(2, 10);
const STATUS_TONE = { draft: "neutral", published: "success", archived: "warning" } as const;

/**
 * What each invite outcome means, in words an employer can act on.
 *
 * `logged` is deliberately not styled as success. It means no SMTP is
 * configured, so the invite was written to a server log and the candidate
 * received nothing -- reading that as "sent" is how someone waits a week for
 * a reply to an email that never left.
 */
const INVITE_READING: Record<string, { tone: "success" | "warning" | "error" | "neutral"; text: string }> = {
  sent: { tone: "success", text: "Emailed" },
  logged: { tone: "warning", text: "Not delivered — no mail server configured" },
  no_account: { tone: "warning", text: "No account yet — not told" },
  failed: { tone: "error", text: "Email failed" },
  not_sent: { tone: "neutral", text: "No invite sent" },
};

export default function AssessmentBuilder() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState("");

  // Which section a bank question is going into. An empty string means
  // "a new one", which is what an empty assessment needs.
  const [bankTarget, setBankTarget] = useState<string | null>(null);
  // Who has been assigned this, and whether anyone actually told them.
  // invite_status was persisted for exactly this and then only ever shown in
  // an alert that the employer dismissed -- which is not "they can see weeks
  // later which candidates were never reached", it is a sentence that
  // appeared once.
  const [assigned, setAssigned] = useState<Assignment[]>([]);
  const [resending, setResending] = useState<string | null>(null);

  const [jd, setJd] = useState("");
  const [interviewType, setInterviewType] = useState("technical");
  const [difficulty, setDifficulty] = useState("medium");
  const [numQuestions, setNumQuestions] = useState(3);
  const [useCulture, setUseCulture] = useState(false);
  const [usernames, setUsernames] = useState("");

  const load = useCallback(() => {
    if (!id) return;
    assessmentApi.get(id).then(setAssessment);
    assessmentApi.assignments(id).then(setAssigned).catch(() => setAssigned([]));
  }, [id]);
  useEffect(load, [load]);

  if (!assessment) return <PageLoader label="Loading assessment…" />;

  const patch = async (body: Partial<Assessment>) => {
    setSaving(true);
    try {
      setAssessment(await assessmentApi.update(assessment.id, body));
    } finally {
      setSaving(false);
    }
  };

  const togglePermission = (key: keyof AssessmentPermissions) =>
    patch({ permissions: { ...assessment.permissions, [key]: !assessment.permissions[key] } });

  /**
   * Turning the assistant on turns the defence on with it.
   *
   * Not a hidden coupling: it flips a switch the author can see, sitting
   * right below, and can flip back. Permitting an agent without asking
   * anyone to account for what it wrote leaves the assessment reporting AI
   * usage and judging nothing -- which is the default every competitor
   * already ships, and not the one to land on by accident. Turning the
   * assistant back off leaves the defence where the author put it.
   */
  const enableAssistant = () => {
    const on = !assessment.permissions.allow_ai_assistant;
    patch({
      permissions: {
        ...assessment.permissions,
        allow_ai_assistant: on,
        require_code_defence: on || !!assessment.permissions.require_code_defence,
      },
    });
  };

  const generate = async () => {
    if (jd.trim().length < 50) {
      alert("Job description must be at least 50 characters.");
      return;
    }
    setBusy("Generating questions…");
    try {
      const updated = await assessmentApi.generateFromJd(assessment.id, {
        job_description: jd,
        interview_type: interviewType,
        difficulty,
        num_questions: numQuestions,
        use_culture_grounding: useCulture,
      });
      setAssessment(updated);
      setJd("");
    } catch (e: any) {
      alert(e?.response?.data?.detail || "Generation failed — is Ollama running?");
    } finally {
      setBusy("");
    }
  };

  const addMcqSection = () => {
    const question: AssessmentQuestion = {
      id: uid(),
      type: "mcq",
      prompt: "New multiple-choice question",
      options: [
        { id: uid(), text: "Option A", is_correct: true },
        { id: uid(), text: "Option B", is_correct: false },
      ],
      expected_duration_mins: 2,
      scoring_mode: "auto",
      max_score: 5,
      skill_tags: [],
      evaluation_criteria: [],
    };
    patch({ sections: [...assessment.sections, { id: uid(), title: "Multiple Choice", questions: [question] }] });
  };

  const remove = async () => {
    if (!assessment) return;
    // One confirm, naming the thing. The server refuses outright once anyone
    // has been assigned it, so the dangerous case cannot get this far -- this
    // guards against the ordinary slip of deleting the wrong draft.
    if (!confirm(`Delete "${assessment.title}"? This cannot be undone.`)) return;
    setBusy("Deleting…");
    try {
      await assessmentApi.remove(assessment.id);
      navigate("/employer");
    } catch (e: any) {
      // The 409 explains that candidates are attached and points at
      // archiving. Surfacing the server's own sentence beats inventing a
      // vaguer one here.
      alert(e?.response?.data?.detail || "Could not delete this assessment.");
    } finally {
      setBusy("");
    }
  };

  const resend = async (assignment: Assignment) => {
    if (!assessment) return;
    setResending(assignment.id);
    try {
      const { invite_status } = await assessmentApi.resendInvite(
        assessment.id,
        assignment.id,
      );
      // Update in place rather than refetching: the row the employer is
      // looking at should change, and a list that reorders under the cursor
      // is its own small cruelty.
      setAssigned((rows) =>
        rows.map((r) => (r.id === assignment.id ? { ...r, invite_status } : r)),
      );
      if (invite_status === "no_account") {
        alert(
          `${assignment.candidate_username} still has no account, so there is ` +
            "no address to send to. They will see the assessment when they sign " +
            "up with that username.",
        );
      }
    } catch (e: any) {
      alert(e?.response?.data?.detail || "Could not resend the invite.");
    } finally {
      setResending(null);
    }
  };

  const addFileUploadSection = () => {
    const question: AssessmentQuestion = {
      id: uid(),
      type: "file_upload",
      prompt: "Upload your take-home submission",
      expected_duration_mins: 30,
      // Manual, deliberately. Nothing here opens a PDF or runs a zip, and a
      // number invented for a document nobody has read is worse than saying
      // a human has not looked yet -- which is what "manual" already
      // reports.
      scoring_mode: "manual",
      max_score: 5,
      skill_tags: [],
      evaluation_criteria: [],
    };
    patch({
      sections: [
        ...assessment!.sections,
        { id: uid(), title: "File upload", questions: [question] },
      ],
    });
  };

  const addLiveInterviewSection = () => {
    const question: AssessmentQuestion = {
      id: uid(),
      type: "live_interview",
      prompt: "Live interview with the team",
      expected_duration_mins: 45,
      // Manual: a person conducts this and scores it afterwards. The
      // question's job inside the assessment is to tell the candidate when
      // it is and how to join, which is the part nobody was being told.
      scoring_mode: "manual",
      max_score: 5,
      skill_tags: [],
      evaluation_criteria: [],
    };
    patch({
      sections: [
        ...assessment!.sections,
        { id: uid(), title: "Live interview", questions: [question] },
      ],
    });
  };

  const assign = async () => {
    const list = usernames.split(/[,\s]+/).map((u) => u.trim()).filter(Boolean);
    if (!list.length) return;
    setBusy("Assigning…");
    try {
      const created = await assessmentApi.assign(assessment.id, list);
      setUsernames("");
      assessmentApi.assignments(assessment.id).then(setAssigned).catch(() => {});

      // "Assigned to 3 candidates" used to be the whole message, and nothing
      // emailed anybody -- so an employer believed three people had been
      // invited while three people had no idea. The counts below are the
      // point of the change: say who was actually reached.
      const rows = Array.isArray(created) ? created : [];
      const unreachable = rows.filter((a) => a.invite_status === "no_account");
      const failed = rows.filter((a) => a.invite_status === "failed");
      const notified = rows.length - unreachable.length - failed.length;

      const parts = [`Assigned to ${rows.length} candidate(s).`];
      if (notified) parts.push(`${notified} invited by email.`);
      if (unreachable.length) {
        parts.push(
          `${unreachable.length} have no account yet (${unreachable
            .map((a) => a.candidate_username)
            .join(", ")}), so they have not been told — they will see the ` +
            `assessment when they sign up with that username.`,
        );
      }
      if (failed.length) {
        parts.push(`${failed.length} could not be emailed; try Resend from the panel.`);
      }
      alert(parts.join(" "));
    } catch (e: any) {
      alert(e?.response?.data?.detail || "Assign failed.");
    } finally {
      setBusy("");
    }
  };

  /**
   * Put a question into the library.
   *
   * The title is asked for rather than taken from the prompt: a prompt is
   * what a candidate reads and is often several paragraphs, and a library
   * whose entries are each a wall of text is one nobody scans twice.
   */
  const saveQuestionToBank = async (question: AssessmentQuestion) => {
    const title = prompt("Name this question for the bank:", question.prompt.slice(0, 60));
    if (!title?.trim()) return;
    const tags = window.prompt("Tags, comma separated (optional):", question.skill_tags.join(", "));
    const difficulty = window.prompt("Difficulty — easy, medium or hard (optional):", "");
    try {
      await assessmentApi.saveToBank({
        title: title.trim(),
        type: question.type,
        prompt: question.prompt,
        // Sent as typed; the backend drops anything it does not recognise
        // rather than guessing, so a typo becomes "unrated" and not "hard".
        difficulty: difficulty?.trim() || undefined,
        tags: (tags ?? "").split(",").map((t) => t.trim()).filter(Boolean),
        options: question.options ?? null,
        starter_code: question.starter_code ?? null,
        test_cases: question.test_cases ?? null,
        expected_duration_mins: question.expected_duration_mins,
        scoring_mode: question.scoring_mode,
        max_score: question.max_score,
        skill_tags: question.skill_tags,
        evaluation_criteria: question.evaluation_criteria,
      });
      alert("Saved to the question bank.");
    } catch (e: any) {
      alert(e?.response?.data?.detail || "Could not save it to the bank.");
    }
  };

  const saveTemplate = async () => {
    const name = prompt("Template name:", assessment.title);
    if (!name) return;
    await assessmentApi.saveAsTemplate(assessment.id, name);
    alert("Saved as a reusable template.");
  };

  const totalQuestions = assessment.sections.reduce((n, s) => n + s.questions.length, 0);
  const published = assessment.status === "published";

  return (
    <div className="min-h-screen bg-[var(--background)]">
      {/* Toolbar */}
      <header className="sticky top-0 z-40 border-b border-[var(--border)] glass">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-3 px-5">
          <button
            onClick={() => navigate("/employer")}
            className="flex items-center gap-1.5 rounded-[var(--radius-control)] px-2 py-1 text-sm text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
          >
            <ArrowLeft size={16} /> Back
          </button>
          <div className="flex min-w-0 items-center gap-2.5">
            <h1 className="truncate text-base font-semibold text-[var(--text)]">{assessment.title}</h1>
            <Badge tone={STATUS_TONE[assessment.status]} dot>{assessment.status}</Badge>
            {saving && <span className="text-xs text-[var(--text-muted)]">saving…</span>}
          </div>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <Button variant="ghost" size="sm" onClick={saveTemplate} leftIcon={<Save size={15} />}>
              Save as template
            </Button>
            {published ? (
              /* Archiving is the lifecycle for an assessment in use, and the
                 delete route refuses one with candidates attached. Offering
                 Archive here rather than a Delete that will be refused. */
              <Button
                variant="ghost"
                size="sm"
                onClick={() => patch({ status: "archived" })}
                leftIcon={<Archive size={15} />}
              >
                Archive
              </Button>
            ) : (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={remove}
                  loading={busy === "Deleting…"}
                  leftIcon={<Trash2 size={15} />}
                >
                  Delete
                </Button>
                <Button size="sm" onClick={() => patch({ status: "published" })} disabled={totalQuestions === 0} leftIcon={<Upload size={15} />}>
                  Publish
                </Button>
              </>
            )}
          </div>
        </div>
      </header>

      <QuestionBank
        open={bankTarget !== null}
        onClose={() => setBankTarget(null)}
        assessmentId={assessment.id}
        sectionId={bankTarget || undefined}
        onAdded={setAssessment}
      />

      <main className="mx-auto grid max-w-6xl gap-6 px-5 py-6 lg:grid-cols-3">
        {/* Left: builder */}
        <div className="space-y-5 lg:col-span-2">
          {/* JD generation */}
          <Card>
            <div className="border-b border-[var(--border)] px-5 py-4">
              <div className="flex items-center gap-2">
                <Sparkles size={16} className="text-[var(--accent)]" />
                <h2 className="text-base font-semibold text-[var(--text)]">Generate from a job description</h2>
              </div>
            </div>
            <div className="space-y-3 px-5 py-4">
              <Textarea
                rows={4}
                value={jd}
                onChange={(e) => setJd(e.target.value)}
                placeholder="Paste the job description… (min 50 characters)"
                className="font-mono text-sm"
              />
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  aria-label="Interview type for generated questions"
                  value={interviewType}
                  onChange={(e) => setInterviewType(e.target.value)}
                  className="w-auto"
                >
                  <option value="technical">Technical</option>
                  <option value="oa">Coding (OA)</option>
                  <option value="system_design">System Design</option>
                  <option value="behavioral">Behavioral</option>
                </Select>
                <Select
                  aria-label="Difficulty for generated questions"
                  value={difficulty}
                  onChange={(e) => setDifficulty(e.target.value)}
                  className="w-auto"
                >
                  <option value="easy">Easy</option>
                  <option value="medium">Medium</option>
                  <option value="hard">Hard</option>
                </Select>
                <Input
                  aria-label="How many questions to generate"
                  type="number"
                  min={1}
                  max={10}
                  value={numQuestions}
                  onChange={(e) => setNumQuestions(Number(e.target.value))}
                  className="w-20"
                />
                <label className="flex cursor-pointer items-center gap-2 text-sm text-[var(--text-secondary)]">
                  <input type="checkbox" checked={useCulture} onChange={(e) => setUseCulture(e.target.checked)} className="accent-[var(--accent)]" />
                  Ground in culture
                </label>
                <Button size="sm" onClick={generate} loading={busy === "Generating questions…"}>
                  Generate
                </Button>
              </div>
            </div>
          </Card>

          {/* Sections */}
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-[var(--text)]">
              Sections{" "}
              <span className="text-sm font-normal text-[var(--text-muted)]">· {totalQuestions} questions</span>
            </h2>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setBankTarget("")}
                leftIcon={<Library size={15} />}
              >
                Add from bank
              </Button>
              <Button variant="secondary" size="sm" onClick={addMcqSection} leftIcon={<Plus size={15} />}>
                Add MCQ section
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={addFileUploadSection}
                leftIcon={<Plus size={15} />}
              >
                Add file upload
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={addLiveInterviewSection}
                leftIcon={<Plus size={15} />}
              >
                Add live interview
              </Button>
            </div>
          </div>

          {assessment.sections.length === 0 ? (
            <Card className="px-5 py-10 text-center">
              <p className="text-sm text-[var(--text-muted)]">
                No questions yet. Pick one from the question bank, generate from a JD
                above, or add an MCQ section.
              </p>
            </Card>
          ) : (
            assessment.sections.map((section) => (
              <Card key={section.id}>
                <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3">
                  <h3 className="text-sm font-semibold text-[var(--text-secondary)]">{section.title}</h3>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setBankTarget(section.id)}
                    leftIcon={<Library size={14} />}
                  >
                    Add from bank
                  </Button>
                </div>
                <ul className="divide-y divide-[var(--border)]">
                  {section.questions.map((q, i) => (
                    <li key={q.id} className="px-5 py-4">
                      <div className="mb-1.5 flex items-center gap-2">
                        <Badge tone="accent">{q.type}</Badge>
                        <span className="text-xs text-[var(--text-muted)]">
                          {q.scoring_mode} · {q.max_score} pts
                        </span>
                        {/* The other half of the library. A bank an author
                            can only take from fills up with five built-ins
                            and nothing else. */}
                        <Button
                          variant="ghost"
                          size="sm"
                          className="ml-auto"
                          onClick={() => saveQuestionToBank(q)}
                          leftIcon={<Library size={13} />}
                        >
                          Save to bank
                        </Button>
                      </div>
                      <p className="text-sm text-[var(--text)]">
                        <span className="text-[var(--text-muted)]">{i + 1}.</span> {q.prompt}
                      </p>
                      {q.options && (
                        <ul className="mt-2 space-y-1 pl-4">
                          {q.options.map((o) => (
                            <li key={o.id} className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
                              <span className={o.is_correct ? "text-[var(--success)]" : "text-[var(--text-disabled)]"}>
                                {o.is_correct ? "✓" : "○"}
                              </span>
                              {o.text}
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  ))}
                </ul>
              </Card>
            ))
          )}
        </div>

        {/* Right: settings rail */}
        <div className="space-y-5">
          {/* Reviewer-side policy, deliberately NOT among the proctoring
              permissions below: those describe the candidate's environment,
              this describes what the people reading the results are shown. */}
          <Card>
            <div className="border-b border-[var(--border)] px-5 py-4">
              <h2 className="text-base font-semibold text-[var(--text)]">Review</h2>
            </div>
            <label className="flex cursor-pointer items-start justify-between gap-3 px-5 py-4">
              <span>
                <span className="text-sm font-medium text-[var(--text)]">Blind review</span>
                <span className="mt-0.5 block text-xs leading-relaxed text-[var(--text-muted)]">
                  Hide each candidate's name until the reviewer has filed their own
                  review of them. The same moment that releases other reviewers'
                  scorecards.
                </span>
              </span>
              <input
                type="checkbox"
                className="mt-0.5 accent-[var(--accent)]"
                aria-label="Blind review"
                checked={!!assessment.blind_review}
                onChange={() => patch({ blind_review: !assessment.blind_review })}
              />
            </label>
          </Card>

          <Card>
            <div className="border-b border-[var(--border)] px-5 py-4">
              <h2 className="text-base font-semibold text-[var(--text)]">Proctoring & permissions</h2>
            </div>
            <div className="divide-y divide-[var(--border)]">
              {PERMISSION_LABELS.map(({ key, label, hint }) => {
                const on = !!assessment.permissions[key];
                return (
                  <button
                    key={key}
                    // Without this the label is readable and the state is
                    // not: a screen reader announced "Block tab switching"
                    // identically whether proctoring was on or off. The
                    // colour of the pill was the only indication, which is
                    // not an indication. QuestionBank and the recruiter
                    // ratings already do this; this panel did not.
                    aria-pressed={on}
                    onClick={() => togglePermission(key)}
                    className="flex w-full items-center justify-between px-5 py-3 text-left transition-colors hover:bg-[var(--surface-2)]"
                  >
                    <div>
                      <p className="text-sm font-medium text-[var(--text)]">{label}</p>
                      <p className="text-xs text-[var(--text-muted)]">{hint}</p>
                    </div>
                    <span
                      className={`relative h-5 w-9 shrink-0 rounded-[var(--radius-pill)] transition-colors ${
                        on ? "bg-[var(--accent)]" : "bg-[var(--surface-3)]"
                      }`}
                    >
                      <span
                        className={`absolute top-0.5 h-4 w-4 rounded-[var(--radius-pill)] bg-white shadow transition-[background-color,border-color,color,box-shadow,transform] ${
                          on ? "left-4" : "left-0.5"
                        }`}
                      />
                    </span>
                  </button>
                );
              })}
            </div>
          </Card>

          {/* Deliberately its own card, not another row in the proctoring
              list. Everything above restricts what a candidate may do; this
              grants something. Sitting between "Block tab switching" and
              "Watermark overlay" it would read as a third lock, which is
              the opposite of what it is. */}
          <Card>
            <div className="border-b border-[var(--border)] px-5 py-4">
              <h2 className="text-base font-semibold text-[var(--text)]">AI assistance</h2>
            </div>
            <div className="px-5 py-4">
              <button
                // Same reasoning as the defence switch below: the state goes
                // on the focusable control, not on a decorative pill inside
                // it carrying a duplicate name.
                aria-pressed={!!assessment.permissions.allow_ai_assistant}
                onClick={enableAssistant}
                className="flex w-full items-center justify-between text-left"
              >
                <div className="pr-4">
                  <p className="text-sm font-medium text-[var(--text)]">
                    Allow the in-IDE assistant
                  </p>
                  <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">
                    Ask, Plan and Agent modes on coding questions.
                  </p>
                </div>
                <span
                  aria-hidden="true"
                  className={`relative h-5 w-9 shrink-0 rounded-[var(--radius-pill)] transition-colors ${
                    assessment.permissions.allow_ai_assistant
                      ? "bg-[var(--accent)]"
                      : "bg-[var(--surface-3)]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 h-4 w-4 rounded-[var(--radius-pill)] bg-white shadow transition-[background-color,border-color,color,box-shadow,transform] ${
                      assessment.permissions.allow_ai_assistant ? "left-4" : "left-0.5"
                    }`}
                  />
                </span>
              </button>

              {/* What the author is actually choosing. Turning this on
                  changes what the assessment measures, and that is worth
                  saying once, here, rather than leaving them to discover it
                  from the results. */}
              <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                {assessment.permissions.allow_ai_assistant ? (
                  <>
                    You are measuring whether a candidate can direct an assistant and
                    account for what it produces. Every message is recorded and the panel
                    reports how much of their code came from the agent.
                  </>
                ) : (
                  <>
                    Candidates write coding answers unaided. Turn this on to measure how
                    they work with an assistant instead — usage and code attribution are
                    reported to you either way.
                  </>
                )}
              </p>

              {/* The second half, and the half that does the measuring.
                  Its own switch rather than a behaviour folded into the one
                  above: an unaided screen can ask people to account for
                  their work too, and a stage the author cannot see is a
                  stage they cannot turn off when it does not suit them. */}
              <div className="mt-4 border-t border-[var(--border)] pt-4">
                <button
                  // The state belongs on the control that is actually
                  // focusable. It used to sit on the decorative pill below
                  // as role="switch" + aria-checked, which nested one
                  // interactive control inside another and announced the
                  // same name twice.
                  aria-pressed={!!assessment.permissions.require_code_defence}
                  onClick={() => togglePermission("require_code_defence")}
                  className="flex w-full items-center justify-between text-left"
                >
                  <div className="pr-4">
                    <p className="text-sm font-medium text-[var(--text)]">
                      Ask them to explain their code
                    </p>
                    <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">
                      After submitting, spoken or typed, graded against what they wrote.
                    </p>
                  </div>
                  <span
                    // Purely the picture of the switch now; the button above
                    // carries the role, the name and the state.
                    aria-hidden="true"
                    className={`relative h-5 w-9 shrink-0 rounded-[var(--radius-pill)] transition-colors ${
                      assessment.permissions.require_code_defence
                        ? "bg-[var(--accent)]"
                        : "bg-[var(--surface-3)]"
                    }`}
                  >
                    <span
                      className={`absolute top-0.5 h-4 w-4 rounded-[var(--radius-pill)] bg-white shadow transition-[background-color,border-color,color,box-shadow,transform] ${
                        assessment.permissions.require_code_defence ? "left-4" : "left-0.5"
                      }`}
                    />
                  </span>
                </button>

                <p className="mt-3 text-xs leading-relaxed text-[var(--text-muted)]">
                  {assessment.permissions.require_code_defence ? (
                    <>
                      Questions are written from the code they actually submitted, so they
                      cannot be prepared for, and the answers are checked against that
                      code. You get a score for the explanation and one for whether it
                      described their own work.
                    </>
                  ) : assessment.permissions.allow_ai_assistant ? (
                    <>
                      Without this you will see how much came from the agent and nothing
                      about whether they understood it — which is the measurement this
                      format exists for.
                    </>
                  ) : (
                    <>
                      Turn this on to have candidates account for what they wrote, whether
                      or not an assistant was involved.
                    </>
                  )}
                </p>
              </div>
            </div>
          </Card>

          <Card>
            <div className="border-b border-[var(--border)] px-5 py-4">
              <h2 className="text-base font-semibold text-[var(--text)]">Assign candidates</h2>
            </div>
            <div className="px-5 py-4">
              {!published ? (
                <p className="text-sm text-[var(--warning)]">Publish the assessment to assign it.</p>
              ) : (
                <>
                  <Label>Usernames</Label>
                  <Textarea
                    rows={3}
                    value={usernames}
                    onChange={(e) => setUsernames(e.target.value)}
                    placeholder="alice, bob carol — comma or space separated"
                    className="text-sm"
                  />
                  <Button className="mt-3 w-full" onClick={assign} loading={busy === "Assigning…"}>
                    Assign
                  </Button>

                  {assigned.length > 0 && (
                    <div className="mt-5 border-t border-[var(--border)] pt-4">
                      <SectionTitle>Assigned</SectionTitle>
                      <ul className="mt-2 space-y-2">
                        {assigned.map((a) => {
                          const reading =
                            INVITE_READING[a.invite_status ?? "not_sent"] ??
                            INVITE_READING.not_sent;
                          const reachable = a.invite_status !== "sent";
                          return (
                            <li
                              key={a.id}
                              className="flex items-center justify-between gap-3 rounded-[var(--radius-control)] border border-[var(--border)] px-3 py-2"
                            >
                              <div className="min-w-0">
                                <p className="truncate text-sm text-[var(--text)]">
                                  {a.candidate_username}
                                </p>
                                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                                  {reading.text}
                                </p>
                              </div>
                              <div className="flex shrink-0 items-center gap-2">
                                <Badge tone={reading.tone}>{a.status}</Badge>
                                {reachable && (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    loading={resending === a.id}
                                    onClick={() => resend(a)}
                                  >
                                    Resend
                                  </Button>
                                )}
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}
                </>
              )}
            </div>
          </Card>
        </div>
      </main>
    </div>
  );
}
