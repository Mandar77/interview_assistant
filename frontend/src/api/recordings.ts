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

/**
 * Called as the bytes go out, with 0-100, or `null` when the browser cannot
 * say how many there are in total.
 *
 * `null` rather than a guess. A take-home answer can be 10 MB and a recorded
 * one 25 MB, and on a slow connection the only thing distinguishing a working
 * upload from a hung one is a number that moves. A number that moves without
 * knowing where it is going is worse than a spinner, because the spinner does
 * not claim to know.
 */
export type ProgressFn = (percent: number | null) => void;

/**
 * axios reports `progress` as a fraction, but only when the total is known;
 * it throttles these to three a second, so this runs rarely enough that the
 * arithmetic does not matter.
 */
function reporter(onProgress?: ProgressFn) {
  if (!onProgress) return undefined;
  return (e: { loaded: number; total?: number; progress?: number }) => {
    if (typeof e.progress === "number") {
      onProgress(Math.round(Math.max(0, Math.min(1, e.progress)) * 100));
    } else if (typeof e.total === "number" && e.total > 0) {
      onProgress(Math.round(Math.max(0, Math.min(1, e.loaded / e.total)) * 100));
    } else {
      onProgress(null);
    }
  };
}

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
  onProgress?: ProgressFn,
): Promise<StoredRecording> {
  const form = new FormData();
  form.append("audio", audio, filename);
  const { data } = await api.post<StoredRecording>(path(attemptId, questionId), form, {
    onUploadProgress: reporter(onProgress),
  });
  return data;
}

/** Store the file a candidate uploaded for one answer. */
export async function uploadAnswerFile(
  attemptId: string,
  questionId: string,
  file: File,
  onProgress?: ProgressFn,
): Promise<StoredRecording> {
  const form = new FormData();
  form.append("upload", file, file.name);
  const { data } = await api.post<StoredRecording>(
    `${path(attemptId, questionId)}/file`,
    form,
    { onUploadProgress: reporter(onProgress) },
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
