/**
 * recordings — upload and play back a recorded spoken answer.
 * Location: frontend/src/api/recordings.ts
 *
 * The playback endpoint answers in one of two shapes, because the two storage
 * backends can do different things. Supabase can mint a signed URL, so the
 * audio goes straight from the bucket to the browser and never touches the
 * API instance -- which is the point of having object storage on a 512 MB box
 * that is also running an interview. A local directory cannot sign anything,
 * so there the bytes are streamed through the API instead.
 *
 * Callers should not have to know which. `fetchPlayback` returns a URL either
 * way, plus a `release` to call when done: in the streamed case that URL is
 * an object URL, and a page that forgets to revoke it keeps the whole audio
 * blob alive in memory for as long as the tab is open.
 */

import { api } from "./client";

const BASE = "/api/v1/recordings";

export interface StoredRecording {
  attempt_id: string;
  question_id: string;
  /** "audio" for a spoken answer, "file" for an uploaded document. */
  kind?: "audio" | "file";
  /** The name the candidate's file had, for a reviewer's download. */
  filename?: string | null;
  /** The key to put in AnswerSubmission.file_ref. */
  file_ref: string;
  content_type: string;
  bytes: number;
  recorded_at: string;
}

export interface Playback {
  url: string;
  /** Call when the audio element is done with it. No-op for signed URLs. */
  release: () => void;
}

function path(attemptId: string, questionId: string): string {
  return `${BASE}/${encodeURIComponent(attemptId)}/${encodeURIComponent(questionId)}`;
}

/** Store the audio for one answer. */
export async function uploadRecording(
  attemptId: string,
  questionId: string,
  audio: Blob,
  filename = "answer.webm",
): Promise<StoredRecording> {
  const form = new FormData();
  form.append("audio", audio, filename);
  const { data } = await api.post<StoredRecording>(path(attemptId, questionId), form);
  return data;
}

/** Store the file a candidate uploaded for one answer. */
export async function uploadAnswerFile(
  attemptId: string,
  questionId: string,
  file: File,
): Promise<StoredRecording> {
  const form = new FormData();
  form.append("upload", file, file.name);
  const { data } = await api.post<StoredRecording>(
    `${path(attemptId, questionId)}/file`,
    form,
  );
  return data;
}

/**
 * A URL the browser can play, whichever way the server answered.
 *
 * Requested as a blob so the streamed case works; a JSON answer is then read
 * back out of that blob. Sniffing the content type rather than the status,
 * because both shapes are a 200.
 */
export async function fetchPlayback(
  attemptId: string,
  questionId: string,
): Promise<Playback> {
  const resp = await api.get(path(attemptId, questionId), { responseType: "blob" });
  const contentType = String(resp.headers?.["content-type"] ?? "");

  if (contentType.includes("application/json")) {
    const body = JSON.parse(await (resp.data as Blob).text());
    return { url: String(body.url ?? ""), release: () => {} };
  }

  const objectUrl = URL.createObjectURL(resp.data as Blob);
  return { url: objectUrl, release: () => URL.revokeObjectURL(objectUrl) };
}
