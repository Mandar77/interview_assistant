/**
 * AnswerRecorder — record a spoken answer, store it, play it back.
 * Location: frontend/src/components/AnswerRecorder.tsx
 *
 * `video_answer` has always been a real question type here: the question bank
 * produces them and the scorer scores them. What a candidate actually saw was
 * a textarea captioned "Type your answer…", because AttemptRunner had no
 * branch for the type and `AnswerSubmission.file_ref` was never populated by
 * anything. This is that branch.
 *
 * Audio, not video, and the UI says so rather than implying otherwise. A
 * ten-minute 720p recording is 50-100 MB; the upload path caps at 25 MB
 * (Groq's transcription limit), the instance has 512 MB, and free-tier object
 * storage would be gone after a handful of attempts. Opus audio is about
 * 1 MB per five minutes.
 *
 * Why this is separate from AudioRecorder: that one streams 250 ms chunks to
 * the live transcriber and deliberately keeps none of them. This one keeps
 * every chunk and hands over a single blob at the end. Same API, opposite
 * jobs, and merging them would mean a flag that changes what the component is
 * for.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, Play, RotateCcw, Square } from "lucide-react";

import { fetchPlayback, uploadRecording } from "../api/recordings";
import { Button } from "../ui";

/** Mirrors MAX_AUDIO_BYTES in backend/utils/uploads.py. */
const MAX_BYTES = 25 * 1024 * 1024;

/** Chunk interval. Large enough not to churn, small enough to lose little. */
const TIMESLICE_MS = 1000;

type Phase = "idle" | "recording" | "uploading" | "stored" | "error";

interface Props {
  attemptId: string;
  questionId: string;
  /** Set once the server has the audio, so the answer can carry it. */
  onStored: (fileRef: string) => void;
  /** A ref already stored for this question, restored from an autosave. */
  existingRef?: string | null;
  disabled?: boolean;
}

function mmss(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export default function AnswerRecorder({
  attemptId,
  questionId,
  onStored,
  existingRef,
  disabled,
}: Props) {
  const [phase, setPhase] = useState<Phase>(existingRef ? "stored" : "idle");
  /** 0–100 as the recording uploads, or null while the total is unknown. */
  const [sent, setSent] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [playbackUrl, setPlaybackUrl] = useState<string | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const releaseRef = useRef<(() => void) | null>(null);

  // An object URL holds the whole audio blob alive until it is revoked, and
  // this component can create several in one sitting.
  useEffect(() => {
    return () => {
      releaseRef.current?.();
      streamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  useEffect(() => {
    if (phase !== "recording") return;
    const id = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [phase]);

  const store = useCallback(
    async (blob: Blob) => {
      if (blob.size === 0) {
        setPhase("error");
        setError("Nothing was recorded. Check that your microphone is working.");
        return;
      }
      if (blob.size > MAX_BYTES) {
        setPhase("error");
        setError(
          `That recording is ${Math.round(blob.size / (1024 * 1024))} MB, over the ` +
            `${Math.round(MAX_BYTES / (1024 * 1024))} MB limit. Record a shorter answer.`,
        );
        return;
      }
      setPhase("uploading");
      setSent(0);
      try {
        const stored = await uploadRecording(
          attemptId,
          questionId,
          blob,
          undefined,
          setSent,
        );
        onStored(stored.file_ref);
        setPhase("stored");
        setError(null);
      } catch {
        // The blob is gone once this component unmounts, so say plainly that
        // re-recording is the way back rather than implying it was saved.
        setPhase("error");
        setError("Your answer could not be uploaded. Record it again to retry.");
      }
    },
    [attemptId, questionId, onStored],
  );

  const start = useCallback(async () => {
    setError(null);
    setSeconds(0);
    chunksRef.current = [];
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
      streamRef.current = stream;

      const recorder = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus" });
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        void store(new Blob(chunksRef.current, { type: "audio/webm" }));
      };
      recorderRef.current = recorder;
      recorder.start(TIMESLICE_MS);
      setPhase("recording");
    } catch {
      setPhase("error");
      setError(
        "Microphone access was refused. Allow it in your browser, then try again.",
      );
    }
  }, [store]);

  const stop = useCallback(() => {
    recorderRef.current?.stop();
    recorderRef.current = null;
  }, []);

  const play = useCallback(async () => {
    releaseRef.current?.();
    releaseRef.current = null;
    try {
      const { url, release } = await fetchPlayback(attemptId, questionId);
      releaseRef.current = release;
      setPlaybackUrl(url);
    } catch {
      setError("The recording could not be loaded for playback.");
    }
  }, [attemptId, questionId]);

  const busy = phase === "uploading";

  return (
    <div className="rounded-[var(--radius-panel)] border border-[var(--border)] p-4">
      <div className="flex flex-wrap items-center gap-3">
        {phase === "recording" ? (
          <Button
            variant="secondary"
            onClick={stop}
            disabled={disabled}
            leftIcon={<Square size={16} aria-hidden />}
          >
            Stop recording
          </Button>
        ) : (
          <Button
            onClick={start}
            disabled={disabled}
            loading={busy}
            progress={sent}
            leftIcon={
              phase === "stored" || phase === "error" ? (
                <RotateCcw size={16} aria-hidden />
              ) : (
                <Mic size={16} aria-hidden />
              )
            }
          >
            {phase === "stored" || phase === "error" ? "Record again" : "Record answer"}
          </Button>
        )}

        {phase === "recording" && (
          <span
            role="status"
            className="flex items-center gap-2 text-sm text-[var(--text-muted)]"
          >
            <span
              className="h-2 w-2 rounded-[var(--radius-pill)] bg-[var(--error)]"
              aria-hidden
            />
            Recording {mmss(seconds)}
          </span>
        )}

        {busy && (
          <span role="status" aria-live="polite" className="text-sm text-[var(--text-muted)]">
            {sent === null ? "Uploading…" : sent < 100 ? `Uploading… ${sent}%` : "Saving…"}
          </span>
        )}

        {phase === "stored" && (
          <>
            <span role="status" className="text-sm text-[var(--text-muted)]">
              Answer recorded.
            </span>
            <Button
              variant="ghost"
              onClick={play}
              disabled={disabled}
              leftIcon={<Play size={16} aria-hidden />}
            >
              Play it back
            </Button>
          </>
        )}
      </div>

      {playbackUrl && (
        // eslint-disable-next-line jsx-a11y/media-has-caption
        <audio className="mt-3 w-full" controls src={playbackUrl} data-testid="playback" />
      )}

      {error && (
        <p role="alert" className="mt-3 text-sm text-[var(--error)]">
          {error}
        </p>
      )}

      <p className="mt-3 text-xs text-[var(--text-muted)]">
        This records audio, not video — video would not fit the storage this
        deployment runs on. Your reviewer hears the recording alongside the
        transcript.
      </p>
    </div>
  );
}
