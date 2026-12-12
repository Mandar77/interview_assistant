/**
 * The in-IDE assistant (beta).
 * Location: frontend/src/api/assist.ts
 *
 * Three modes, enforced server-side rather than by asking the model nicely,
 * with every turn recorded. See backend/services/assist_service/modes.py for
 * why enforcement cannot live in a prompt.
 */

import { api } from "./client";
import type { AiUsage } from "./platform";

export type AssistMode = "ask" | "plan" | "agent";

export interface AssistModeInfo {
  key: AssistMode | string;
  label: string;
  description: string;
  /** Only agent mode may hand over working code. */
  writes_code: boolean;
}

export interface AssistReply {
  reply: string;
  mode: string;
  /** The mode stripped code from the reply; shown so it never looks like a bug. */
  redacted: boolean;
  turn: number;
  /** False when the turn happened but could not be logged. Said out loud: a
   *  recruiter-visible record with silent gaps is worse than no record. */
  recorded: boolean;
}

export interface AssistUsage {
  session_id: string;
  total_turns: number;
  by_mode: Record<string, number>;
  redactions: number;
  turns: {
    turn: number;
    mode: string;
    question_id: string | null;
    message: string;
    reply: string;
    redactions: number;
  }[];
}

export interface CodeAttribution {
  /** 0-1 share of the submission also found in agent output, or null when
   *  nothing was submitted. Null is not zero: zero would claim they wrote it. */
  agent_share: number | null;
  submitted_lines: number;
  matched_lines: number;
  agent_turns: number;
  examples: string[];
}

export function getAssistModes() {
  return api
    .get<{ modes: AssistModeInfo[]; default: string }>("/assist/modes")
    .then((r) => r.data);
}

export function askAssistant(body: {
  session_id: string;
  /** Employer assessments only; lets the recruiter panel attribute the code. */
  attempt_id?: string;
  message: string;
  mode: AssistMode;
  question_id?: string;
  code?: string;
  language?: string;
  problem_statement?: string;
}) {
  return api.post<AssistReply>("/assist", body).then((r) => r.data);
}

export function getAssistUsage(sessionId: string) {
  return api.get<AssistUsage>(`/assist/usage/${sessionId}`).then((r) => r.data);
}

/**
 * What the employer is told about this attempt, served to the candidate.
 *
 * Deliberately the same object the recruiter panel renders, not a softened
 * version of it: the measure cannot tell reading the agent's code from
 * pasting it, and the candidate is the only person who can say which it
 * was. A 409 means the attempt is still open -- live, the percentage is
 * something to optimise against by renaming variables.
 */
export function getAttemptAttribution(attemptId: string) {
  return api.get<AiUsage>(`/assist/attempt/${attemptId}`).then((r) => r.data);
}

export function getCodeAttribution(body: {
  session_id: string;
  submitted_code: string;
  question_id?: string;
}) {
  return api.post<CodeAttribution>("/assist/attribution", body).then((r) => r.data);
}
