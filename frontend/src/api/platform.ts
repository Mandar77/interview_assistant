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
}

export interface Assignment {
  id: string;
  assessment_id: string;
  org_id: string;
  candidate_username: string;
  candidate_user_id?: string | null;
  status: string;
  invited_at: string;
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
  /** True when the window closed before the candidate submitted. */
  expired?: boolean;
  submitted_at: string | null;
  verdict: string;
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
  saveAsTemplate: (id: string, name: string, description?: string) =>
    api.post(`/assessments/${id}/save-as-template`, { name, description }).then((r) => r.data),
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
      .post<{ attempt_id: string; overall_score: number; expired?: boolean }>(
        "/workspace/attempts/submit",
        { attempt_id, answers },
      )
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
  candidateDetail: (attempt_id: string) =>
    api.get(`/recruiter/candidates/${attempt_id}`).then((r) => r.data),
  decision: (attempt_id: string, verdict: string, note?: string, send_email = false) =>
    api
      .post("/recruiter/decision", { attempt_id, verdict, note, send_email })
      .then((r) => r.data),
  sendInvite: (body: {
    candidate_email: string;
    candidate_name: string;
    assessment_id: string;
    assignment_id?: string;
  }) => api.post("/recruiter/send-invite", body).then((r) => r.data),
};

export const cultureApi = {
  crawl: (root_url: string, max_pages = 6) =>
    api.post("/culture/crawl", { root_url, max_pages }).then((r) => r.data),
  summary: () => api.get("/culture/summary").then((r) => r.data),
};

export const schedulerApi = {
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
