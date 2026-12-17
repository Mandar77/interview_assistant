/**
 * Platform API client + types (Phases 9-13).
 * Location: frontend/src/api/platform.ts
 *
 * Reuses the shared axios instance from client.ts and attaches the JWT bearer
 * token (stored in localStorage) on every request. Keeps the anonymous
 * mock-interview flow untouched: requests without a token simply omit the
 * Authorization header.
 */

import { api } from "./client";

const TOKEN_KEY = "ia_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

// Attach bearer token to all requests when present.
api.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers = config.headers ?? {};
    (config.headers as Record<string, string>).Authorization = `Bearer ${token}`;
  }
  return config;
});

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type UserRole = "candidate" | "employer_admin" | "employer_member";

export interface PublicUser {
  id: string;
  email: string;
  username: string;
  full_name?: string;
  role: UserRole;
  org_id?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: PublicUser;
}

export type QuestionType =
  | "mcq"
  | "coding"
  | "video_answer"
  | "system_design"
  | "file_upload"
  | "live_interview";

export type ScoringMode = "auto" | "ai" | "manual";

export interface MCQOption {
  id: string;
  text: string;
  is_correct?: boolean;
}

export interface AssessmentQuestion {
  id: string;
  type: QuestionType;
  prompt: string;
  options?: MCQOption[];
  starter_code?: Record<string, string>;
  test_cases?: any[];
  expected_duration_mins: number;
  scoring_mode: ScoringMode;
  max_score: number;
  skill_tags: string[];
  evaluation_criteria: string[];
}

export interface AssessmentSection {
  id: string;
  title: string;
  questions: AssessmentQuestion[];
}

export interface AssessmentPermissions {
  require_mic?: boolean;
  require_camera?: boolean;
  require_screen_share?: boolean;
  force_fullscreen?: boolean;
  block_tab_switch?: boolean;
  block_copy_paste?: boolean;
  watermark?: boolean;
  /** Offer the in-IDE assistant on coding questions. Off by default, so no
   *  existing assessment silently gains it. */
  allow_ai_assistant?: boolean;
  /** Ask the candidate to explain the code they submitted, after they submit,
   *  and grade that explanation against the code. Separate from the assistant
   *  toggle: an unaided screen can ask for a defence too. */
  require_code_defence?: boolean;
}

/**
 * A reusable assessment preset.
 *
 * `built_in: true` marks the starters defined in code rather than saved by
 * the org. They always exist, cannot be edited or deleted, and are the only
 * way a new organisation discovers the AI-assisted format.
 */
export interface AssessmentTemplate {
  id: string;
  org_id: string;
  name: string;
  description?: string;
  sections: AssessmentSection[];
  permissions: AssessmentPermissions;
  built_in?: boolean;
  created_at: string;
}

/**
 * A question in the org's reusable library.
 *
 * A superset of AssessmentQuestion: title, tags and difficulty are how an
 * author FINDS a question, and they are dropped when one is copied into an
 * assessment. `difficulty` is null when nobody labelled it — never inferred,
 * because a filter is only useful if its labels mean something.
 */
export interface BankQuestion {
  id: string;
  org_id: string;
  title: string;
  difficulty: string | null;
  tags: string[];
  type: QuestionType;
  prompt: string;
  options?: MCQOption[] | null;
  starter_code?: Record<string, string> | null;
  test_cases?: any[] | null;
  expected_duration_mins: number;
  scoring_mode: ScoringMode;
  max_score: number;
  skill_tags: string[];
  evaluation_criteria: string[];
  created_at: string;
  /** Built-ins live in code: they cannot be edited or deleted. */
  built_in: boolean;
}

export interface BankListing {
  questions: BankQuestion[];
  /** Every tag in the whole bank with its count — not just the filtered slice. */
  tags: { tag: string; count: number }[];
  /** How many questions the bank holds in total, before filtering. */
  total: number;
}

export interface Assessment {
  id: string;
  org_id: string;
  title: string;
  description?: string;
  status: "draft" | "published" | "archived";
  sections: AssessmentSection[];
  permissions: AssessmentPermissions;
  setup_guides: any[];
  job_description?: string;
  created_at: string;
  /** Hide the candidate's name from a reviewer until they have filed their
   *  own review of that attempt — the same condition that releases other
   *  people's reviews. */
  blind_review?: boolean;
}

/**
 * What became of an invite. Named rather than inlined so the resend endpoint
 * and the assignment row cannot drift into different spellings of the same
 * set -- which they immediately did when one of them was `string`.
 *
 * "logged" is not success: it means no SMTP is configured and the candidate
 * received nothing.
 */
export type InviteStatus = "sent" | "logged" | "no_account" | "failed" | "not_sent";

export interface Assignment {
  id: string;
  assessment_id: string;
  org_id: string;
  candidate_username: string;
  candidate_user_id?: string | null;
  status: string;
  invited_at: string;
  /**
   * What became of the invite email. "no_account" means the username has not
   * been registered, so nobody could be emailed -- the candidate has been
   * assigned and not told, which is the one outcome the UI must not round off
   * to success.
   */
  invite_status?: InviteStatus;
}

/**
 * The weighted integrity read for one attempt.
 *
 * Replaces summing every proctoring event into one count, which made a
 * blocked copy worth as much as a second face on camera. `assessed: false`
 * means nothing was being watched -- which is NOT the same as clean, and the
 * panel must not render it as such.
 */
export interface IntegrityAssessment {
  assessed: boolean;
  score: number;
  level: "none" | "low" | "medium" | "high";
  /** At medium or above: worth a human look, never a verdict. */
  flagged: boolean;
  /** Permissions the author switched ON that capture nothing at all.
   *  Distinct from `not_monitored`, which is what was never asked for. */
  unrecorded?: string[];
  contributions: {
    type: string;
    count: number;
    points: number;
    description: string;
    /** The innocent explanation. Shown so the flag is read as a prompt. */
    caveat: string;
  }[];
  /** Signals this assessment could not have produced. */
  not_monitored: string[];
}

/**
 * Assistant use and code attribution for one attempt.
 *
 * Three states, not one percentage. `available: false` means nobody was
 * recording -- which is NOT the same as the candidate writing it all
 * themselves, and must never render as 0%. The integrity column used to
 * make exactly that mistake by showing "Clean" for unmonitored attempts.
 */
export interface AiUsage {
  available: boolean;
  used: boolean;
  total_turns: number;
  /** 0-1, or null when nothing with code was submitted. */
  overall_agent_share: number | null;
  /** Past the point where "how much of this is theirs" is worth a minute. */
  notable: boolean;
  by_mode?: Record<string, number>;
  /** Code stripped from a non-writing mode: attempts that failed. */
  redactions?: number;
  per_question?: {
    question_id: string | null;
    agent_share: number | null;
    submitted_lines: number;
    matched_lines: number;
    agent_turns: number;
    examples: string[];
  }[];
}

/**
 * One submission matching another.
 *
 * `assistant_explains` is the field that decides how this reads. Two
 * candidates who both asked an agent get the same code back without having
 * met, so on an AI-permitted assessment a high score is the expected
 * outcome and not a finding.
 */
export interface SubmissionMatch {
  attempt_id: string;
  other_attempt_id: string;
  question_id: string | null;
  /** 0-1 share of the smaller fingerprint present in both. */
  similarity: number;
  shared_hashes: number;
  /** Both candidates had the assistant. The model explains the overlap. */
  assistant_explains: boolean;
  /** False when either side had to be tokenised without a parser. */
  structural: boolean;
  /** Above the threshold AND not explained by the assistant. */
  notable: boolean;
}

/**
 * One defence question as the candidate sees it.
 *
 * No `looking_for`: the server strips it. It says in a sentence what a good
 * answer contains, which beside the question would turn the exercise into
 * reading comprehension.
 */
export interface DefenceQuestionCard {
  item: number;
  index: number;
  question_id: string;
  question: string;
  focus: string;
  is_fallback: boolean;
}

export interface DefenceStart {
  status: "pending" | "not_applicable";
  questions: DefenceQuestionCard[];
  expires_at?: string;
  seconds_remaining?: number | null;
  used_fallback_questions?: boolean;
}

export interface DefenceAnswerPayload {
  item: number;
  index: number;
  answer: string;
  /** How it was captured. The grader ignores it; a reviewer does not. */
  channel: "spoken" | "typed";
}

export interface DefenceResultCard {
  question: string;
  focus: string;
  answered: boolean;
  technical: number | null;
  grounding: number | null;
  feedback: string;
  contradictions: string[];
}

export interface DefenceOutcome {
  status: string;
  defence_score: number | null;
  grounding_score: number | null;
  asked: number;
  answered: number;
  late: boolean;
  results: DefenceResultCard[];
}

/**
 * The defence as the recruiter panel reads it.
 *
 * `required: false` means the assessment never asked -- which is a different
 * thing from a candidate who was asked and declined, and the panel must not
 * render them the same way.
 */
export interface DefenceSummary {
  required: boolean;
  status: "not_required" | "not_applicable" | "pending" | "skipped" | "completed";
  defence_score: number | null;
  grounding_score: number | null;
  asked: number;
  answered: number;
  late: boolean;
  used_fallback_questions: boolean;
  grounding_concern: boolean;
}

/**
 * Where one attempt sits among everyone who took the same assessment.
 *
 * `compared: false` means there was nobody to compare against -- an
 * unfiltered panel, or a cohort of one. That is a different answer from
 * "compared, and they are middling", and the panel renders it differently.
 */
export interface CohortStanding {
  compared: boolean;
  /** Scored attempts in the comparison, including this one. 0 when uncompared. */
  cohort_size: number;
  percentile: number | null;
  /** 1-based; ties share the better position. */
  rank: number | null;
  median: number | null;
  /** The cohort is too small for the percentile to carry much. */
  thin: boolean;
  /** Drawer only: the cohort's scores as equal-width buckets across 0-100. */
  distribution?: { from: number; to: number; count: number }[];
}

export interface CandidatePanelRow {
  attempt_id: string;
  assessment_id: string;
  candidate_username: string;
  status: string;
  /** Percentage of available assessment points earned, 0-100. Not a blended rating. */
  overall_score: number | null;
  proctoring_summary: Record<string, number>;
  /** Weighted read of proctoring_summary. Absent on older responses. */
  integrity?: IntegrityAssessment;
  /** Assistant use. Absent on older responses. */
  ai_usage?: AiUsage;
  /** Strongest match against another submission, or null for none.
   *  Null with `compared: false` means nobody was compared -- which is a
   *  different answer from "compared and found nothing". */
  similarity?: SubmissionMatch | null;
  /** Whether a comparison ran at all. Only when filtered to one assessment. */
  compared?: boolean;
  /** Where this score sits in its cohort. Absent on older responses. */
  benchmark?: CohortStanding;
  /** How many have reviewed it and whether they agree. Absent on older responses. */
  review?: ReviewSummary;
  /** True when `candidate_username` is a stand-in, because this reviewer has
   *  not filed their own review of this attempt yet. Absent on older
   *  responses. A pseudonym with no explanation reads as a bug. */
  blinded?: boolean;
  /** True when the window closed before the candidate submitted. */
  expired?: boolean;
  /** Whether they could account for what they submitted. Absent on older
   *  responses; `required: false` means the assessment never asked. */
  defence?: DefenceSummary;
  submitted_at: string | null;
  verdict: string;
}

/**
 * Org-level figures for the insights page.
 *
 * Every rate here is nullable and every count has its denominator beside it.
 * `not_monitored` is deliberately outside `levels`: an attempt nobody was
 * watching is not a clean one, and folding it in is the single most
 * misleading thing this page could do.
 */
export interface OrgInsights {
  scope: {
    assessment_id: string | null;
    assessment_title: string | null;
    /** How many assessments these numbers span. */
    assessments: number;
  };
  totals: {
    invited: number;
    started: number;
    submitted: number;
    reviewed: number;
    /** Of the submitted: how many ran out of time. Still scored. */
    expired: number;
  };
  outcomes: {
    advance: number;
    schedule_live: number;
    reject: number;
    /** Undecided and explicitly pending together: one reviewer's queue. */
    pending: number;
    decided: number;
    /** Over decisions made, never over attempts. Null when nobody decided. */
    advance_rate: number | null;
  };
  scores: {
    scored: number;
    /** Finished but with no score: scoring failed, or every question is manual. */
    unscored: number;
    median: number | null;
    lowest: number | null;
    highest: number | null;
    distribution: { from: number; to: number; count: number }[];
  };
  integrity: {
    monitored: number;
    /** No proctoring was switched on. NOT the same as a clean result. */
    not_monitored: number;
    levels: Record<string, number>;
    flagged: number;
    /** Attempts in which each signal fired at least once, not event totals. */
    signals: { type: string; attempts: number; share: number | null }[];
  };
  defence: {
    asked: number;
    statuses: Record<string, number>;
    graded: number;
    median_score: number | null;
    /** Explanations that did not match the submitted code. A prompt, not a verdict. */
    off_code: number;
  };
}

/** One reviewer's filed opinion. */
export interface StoredReview {
  attempt_id: string;
  reviewer_id: string;
  reviewer_username: string;
  verdict: string;
  /** criterion name -> 1..4. A criterion they skipped is simply absent. */
  ratings: Record<string, number>;
  note: string | null;
  submitted_at: string;
}

/**
 * What reviewers said, without flattening it.
 *
 * `agreement` has a `single` state on purpose: agreement between one person
 * and nobody is not agreement, and a lone review must never render as a
 * consensus. Verdicts are counts, never a mean — a mean of three verdicts
 * is highest exactly when the disagreement matters most.
 */
export interface ReviewSummary {
  count: number;
  verdicts: Record<string, number>;
  agreement: "none" | "single" | "unanimous" | "leaning" | "split";
  criteria: {
    name: string;
    /** Every rating given, sorted. Deliberately not averaged. */
    ratings: number[];
    /** Reviewers who left this one blank. Not a middle value. */
    unrated: number;
    low: number | null;
    high: number | null;
    /** Reviewers landed on opposite sides of a scale with no middle. */
    disputed: boolean;
  }[];
}

/**
 * One line of the org's audit log.
 *
 * Identifiers, not contents: an entry names the actor, the action and the
 * thing acted on. It carries no candidate answers, no email addresses and no
 * assessment questions — the log outlives the rows a deletion request can
 * reach.
 */
export interface AuditEntry {
  org_id: string;
  actor_id: string | null;
  actor_username: string | null;
  action: string;
  /** A readable phrase for the action, or its raw name when unrecognised. */
  description: string;
  target_type: string;
  target_id: string | null;
  /** Small, bounded, impersonal: a verdict, a count, the names of changed fields. */
  detail: Record<string, unknown>;
  at: string;
}

export interface AuditListing {
  entries: AuditEntry[];
  /** The unfiltered total, so a page of 200 of 4,000 can say so. */
  total: number;
  /** Actions actually present, so a filter can be built from them. */
  actions: string[];
}

/** One invite into an organisation, as its admin sees it. */
export interface OrgInvite {
  id: string;
  email: string;
  role: string;
  invited_by_username: string | null;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  state: "pending" | "accepted" | "revoked" | "expired";
}

export interface OrgMember {
  id: string;
  username: string;
  full_name: string | null;
  role: string;
  is_you: boolean;
}

export type ProctoringEventType =
  | "tab_switch"
  | "fullscreen_exit"
  | "face_lost"
  | "multi_face_detected"
  | "mic_muted"
  | "permission_revoked"
  | "copy_blocked"
  | "paste_blocked";

// ---------------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------------

export const authApi = {
  signup: (body: {
    email: string;
    username: string;
    password: string;
    full_name?: string;
    role: UserRole;
    organization_name?: string;
  }) => api.post<TokenResponse>("/auth/signup", body).then((r) => r.data),

  /**
   * Create an account inside the organisation that invited you.
   *
   * A different endpoint from signup, not a flag on it. There is no `role`
   * and no `organization_name` because the invite decides both — and it
   * carries a far looser rate limit, because it needs a token an admin
   * created rather than being driveable by anybody.
   */
  join: (body: {
    email: string;
    username: string;
    password: string;
    full_name?: string;
    invite_token: string;
  }) => api.post<TokenResponse>("/auth/join", body).then((r) => r.data),

  /** What the holder of an invite link may be told, before they have an account. */
  previewInvite: (token: string) =>
    api
      .get<{
        state: "pending" | "accepted" | "revoked" | "expired" | "unknown";
        org_name?: string;
        email?: string;
        role?: string;
        expires_at?: string;
        detail?: string;
      }>(`/auth/org/invites/${encodeURIComponent(token)}/preview`)
      .then((r) => r.data),

  /** Invite one person. The token comes back HERE AND NOWHERE ELSE. */
  createInvite: (email: string, role: string) =>
    api
      .post<{ invite: OrgInvite; token: string }>("/auth/org/invites", { email, role })
      .then((r) => r.data),
  invites: () =>
    api.get<{ invites: OrgInvite[] }>("/auth/org/invites").then((r) => r.data.invites),
  revokeInvite: (id: string) =>
    api.delete(`/auth/org/invites/${id}`).then((r) => r.data),
  members: () =>
    api.get<{ members: OrgMember[] }>("/auth/org/members").then((r) => r.data.members),

  login: (body: { email_or_username: string; password: string }) =>
    api.post<TokenResponse>("/auth/login", body).then((r) => r.data),

  /**
   * Revoke every token issued to the caller before now.
   *
   * Logging out used to be purely local: the browser dropped the token and the
   * token stayed valid for the rest of its hour. On a shared machine that is
   * the whole point of logging out, undone.
   */
  logout: () => api.post<{ status: string }>("/auth/logout").then((r) => r.data),

  me: () => api.get<PublicUser>("/auth/me").then((r) => r.data),

  /**
   * Everything the platform holds about the caller (GDPR Art. 15).
   *
   * Both of these have existed on the server since the data-rights work and
   * had no caller anywhere in the app: the privacy notice printed the curl
   * line and left it there. A right someone has to use a terminal to
   * exercise is a right most people do not have.
   */
  exportMyData: () =>
    api.get<Record<string, unknown>>("/auth/me/export").then((r) => r.data),

  /** Erase the caller's account and personal records (GDPR Art. 17). */
  deleteMyAccount: () =>
    api.delete<{ status: string; deleted?: Record<string, number> }>("/auth/me").then((r) => r.data),
};

// ---------------------------------------------------------------------------
// Employer - assessments
// ---------------------------------------------------------------------------

export const assessmentApi = {
  list: () => api.get<Assessment[]>("/assessments").then((r) => r.data),
  get: (id: string) => api.get<Assessment>(`/assessments/${id}`).then((r) => r.data),
  create: (body: { title: string; description?: string; job_description?: string }) =>
    api.post<Assessment>("/assessments", body).then((r) => r.data),
  update: (id: string, body: Partial<Assessment>) =>
    api.patch<Assessment>(`/assessments/${id}`, body).then((r) => r.data),
  remove: (id: string) => api.delete(`/assessments/${id}`).then((r) => r.data),
  generateFromJd: (
    id: string,
    body: {
      job_description: string;
      interview_type?: string;
      difficulty?: string;
      num_questions?: number;
      section_title?: string;
      use_culture_grounding?: boolean;
    }
  ) => api.post<Assessment>(`/assessments/${id}/generate-from-jd`, body).then((r) => r.data),
  assign: (id: string, candidate_usernames: string[], due_at?: string) =>
    api
      .post<Assignment[]>(`/assessments/${id}/assign`, { candidate_usernames, due_at })
      .then((r) => r.data),
  assignments: (id: string) =>
    api.get<Assignment[]>(`/assessments/${id}/assignments`).then((r) => r.data),
  /**
   * Send one assignment's invite again, by id.
   *
   * By assignment rather than by address: the employer is entitled to know
   * who they invited, but the browser does not need a candidate's email in
   * order to ask for a resend. The server resolves it.
   */
  resendInvite: (assessmentId: string, assignmentId: string) =>
    api
      .post<{ invite_status: InviteStatus }>(
        `/assessments/${assessmentId}/assignments/${assignmentId}/resend`,
      )
      .then((r) => r.data),
  saveAsTemplate: (id: string, name: string, description?: string) =>
    api.post(`/assessments/${id}/save-as-template`, { name, description }).then((r) => r.data),
  bank: (filters: { q?: string; tags?: string; difficulty?: string; type?: string } = {}) =>
    api
      .get<BankListing>("/assessments/bank/list", {
        // Only the filters that are actually set: an empty string reads as
        // "match nothing" on the far side of some query parsers.
        params: Object.fromEntries(
          Object.entries(filters).filter(([, v]) => v),
        ),
      })
      .then((r) => r.data),
  saveToBank: (body: {
    title: string;
    type: string;
    prompt: string;
    difficulty?: string;
    tags?: string[];
    options?: unknown[] | null;
    starter_code?: Record<string, string> | null;
    test_cases?: unknown[] | null;
    expected_duration_mins?: number;
    scoring_mode?: string;
    max_score?: number;
    skill_tags?: string[];
    evaluation_criteria?: string[];
  }) => api.post<BankQuestion>("/assessments/bank", body).then((r) => r.data),
  deleteFromBank: (questionId: string) =>
    api.delete(`/assessments/bank/${questionId}`).then((r) => r.data),
  addFromBank: (assessmentId: string, questionId: string, sectionId?: string) =>
    api
      .post<Assessment>(`/assessments/${assessmentId}/add-from-bank`, {
        question_id: questionId,
        section_id: sectionId,
      })
      .then((r) => r.data),
  templates: () =>
    api.get<AssessmentTemplate[]>("/assessments/templates/list").then((r) => r.data),
  fromTemplate: (templateId: string) =>
    api.post<Assessment>(`/assessments/from-template/${templateId}`).then((r) => r.data),
};

// ---------------------------------------------------------------------------
// Candidate - workspace
// ---------------------------------------------------------------------------

/**
 * What the server says when an attempt starts or resumes.
 *
 * `deadline` and `server_now` arrive together on purpose. The countdown the
 * candidate sees is rendered from the difference between them, not from the
 * device clock, which can be wrong by hours and is trivially changed. The
 * server stays the only authority on whether time has actually run out.
 */
export interface StartAttemptResponse {
  attempt_id: string;
  assessment: Assessment;
  deadline: string | null;
  server_now: string;
  seconds_remaining: number | null;
  /** True when this returned an attempt already in progress. */
  resumed: boolean;
  /** The last autosave, so a reload does not cost the candidate their work. */
  restored_answers: AnswerPayload[];
}

export interface AnswerPayload {
  question_id: string;
  type: QuestionType | string;
  selected_option_ids?: string[];
  code?: string;
  language?: string;
  transcript?: string;
  /**
   * Object key of a recorded spoken answer. The backend has carried this
   * field since the schema was written and nothing ever populated it, which
   * is why a `video_answer` question used to render a plain textarea.
   */
  file_ref?: string;
}

export const workspaceApi = {
  myAssignments: () => api.get("/workspace/my-assignments").then((r) => r.data),
  startAttempt: (assignment_id: string) =>
    api
      .post<StartAttemptResponse>("/workspace/attempts/start", { assignment_id })
      .then((r) => r.data),
  /** Snapshot work in progress. Last write wins; no history is kept. */
  autosave: (attempt_id: string, answers: AnswerPayload[]) =>
    api
      .post<{ saved_at: string; server_now: string; seconds_remaining: number | null }>(
        "/workspace/attempts/autosave",
        { attempt_id, answers },
      )
      .then((r) => r.data),
  logEvent: (attempt_id: string, type: ProctoringEventType, detail?: string) =>
    api.post("/workspace/events", { attempt_id, type, detail }).then((r) => r.data),
  submit: (attempt_id: string, answers: AnswerPayload[]) =>
    api
      // overall_score is the percentage of available points earned (0-100).
      // `expired` is true when the window closed first: the server scored the
      // last autosave rather than this payload.
      .post<{
        attempt_id: string;
        overall_score: number;
        expired?: boolean;
        /** A defence stage is still to come. The client cannot work this out
         *  for itself -- it does not know what counts as defensible code. */
        defence_required?: boolean;
      }>("/workspace/attempts/submit", { attempt_id, answers })
      .then((r) => r.data),

  /** Questions about the code just submitted. Idempotent: a reload returns
   *  the same questions and the same deadline rather than a fresh set. */
  startDefence: (attempt_id: string) =>
    api
      .post<DefenceStart>("/workspace/attempts/defence/start", { attempt_id })
      .then((r) => r.data),
  submitDefence: (attempt_id: string, answers: DefenceAnswerPayload[]) =>
    api
      .post<DefenceOutcome>("/workspace/attempts/defence/submit", {
        attempt_id,
        answers,
      })
      .then((r) => r.data),
  /** Declining, recorded as its own state. A closed tab is not a refusal and
   *  the panel shows the difference to a human deciding about a person. */
  skipDefence: (attempt_id: string) =>
    api
      .post<{ status: string }>("/workspace/attempts/defence/skip", { attempt_id })
      .then((r) => r.data),
};

// ---------------------------------------------------------------------------
// Recruiter + culture + scheduler + ats
// ---------------------------------------------------------------------------

export const recruiterApi = {
  candidates: (assessment_id?: string) =>
    api
      .get<CandidatePanelRow[]>("/recruiter/candidates", {
        params: assessment_id ? { assessment_id } : {},
      })
      .then((r) => r.data),
  analytics: (assessment_id?: string) =>
    api
      .get<OrgInsights>("/recruiter/analytics", {
        params: assessment_id ? { assessment_id } : {},
      })
      .then((r) => r.data),
  audit: (filters: { action?: string; target_id?: string; limit?: number } = {}) =>
    api
      .get<AuditListing>("/recruiter/audit", {
        params: Object.fromEntries(
          Object.entries(filters).filter(([, v]) => v !== undefined && v !== ""),
        ),
      })
      .then((r) => r.data),
  candidateDetail: (attempt_id: string) =>
    api.get(`/recruiter/candidates/${attempt_id}`).then((r) => r.data),
  review: (
    attempt_id: string,
    verdict: string,
    ratings: Record<string, number>,
    note?: string,
  ) =>
    api
      .post<{
        review: StoredReview;
        mine: StoredReview | null;
        others: StoredReview[];
        others_count: number;
        withheld: boolean;
        summary: ReviewSummary;
        criteria: string[];
      }>("/recruiter/review", { attempt_id, verdict, ratings, note })
      .then((r) => r.data),
  decision: (attempt_id: string, verdict: string, note?: string, send_email = false) =>
    api
      .post("/recruiter/decision", { attempt_id, verdict, note, send_email })
      .then((r) => r.data),
  // `sendInvite` lived here and nothing ever called it. Resending is now
  // `assessmentApi.resendInvite`, which goes by assignment id and does not
  // need the browser to hold a candidate's address. POST /recruiter/send-invite
  // remains on the server for sending to an arbitrary address, which no
  // screen currently does -- a helper for a button that does not exist is
  // the thing this codebase keeps having to delete.
};

export const cultureApi = {
  crawl: (root_url: string, max_pages = 6) =>
    api.post("/culture/crawl", { root_url, max_pages }).then((r) => r.data),
  summary: () => api.get("/culture/summary").then((r) => r.data),
};

export interface InterviewSlot {
  id: string;
  org_id: string;
  attempt_id?: string | null;
  candidate_username: string;
  interviewer?: string | null;
  start_time: string;
  end_time: string;
  meeting_link?: string | null;
  status: string;
}

export const schedulerApi = {
  /**
   * The live interviews booked for the signed-in candidate.
   *
   * Slots have always carried a time, an interviewer and a meeting link,
   * and listing them was employer-only -- so the person expected to join
   * the call could not see any of it.
   */
  mySlots: () => api.get<InterviewSlot[]>("/scheduler/my-slots").then((r) => r.data),
  createSlot: (body: {
    candidate_username: string;
    start_time: string;
    end_time: string;
    interviewer?: string;
    attempt_id?: string;
    provider?: string;
    send_email?: boolean;
  }) => api.post("/scheduler/slots", body).then((r) => r.data),
  listSlots: () => api.get("/scheduler/slots").then((r) => r.data),
};
