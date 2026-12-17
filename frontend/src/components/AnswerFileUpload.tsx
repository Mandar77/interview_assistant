/**
 * AnswerFileUpload — the take-home answer that is a file.
 * Location: frontend/src/components/AnswerFileUpload.tsx
 *
 * `file_upload` was a question type nothing could create, nothing rendered
 * and nothing scored. The authoring half now exists in the builder; this is
 * the half a candidate sees.
 *
 * Nothing here scores the file. A file-upload question is manual, which the
 * scorer already reports as "Pending manual review" -- a number invented for
 * a document nobody has opened would be worse than saying a human has not
 * looked yet. So the job of this component is narrow: get the bytes to the
 * server, and be honest about whether that worked.
 *
 * The size and type rules are the server's, restated here only so a
 * candidate learns about a 20 MB file before waiting for the upload rather
 * than after. The server still decides; this is courtesy, not a check.
 */

import { useCallback, useRef, useState } from "react";
import { Paperclip, RotateCcw } from "lucide-react";

import { uploadAnswerFile } from "../api/recordings";
import { Button } from "../ui";

/** Mirrors MAX_DOCUMENT_BYTES in backend/utils/uploads.py. */
const MAX_BYTES = 10 * 1024 * 1024;

const ACCEPT = ".pdf,.zip,.png,.jpg,.jpeg,.txt,.md,.csv";

type Phase = "idle" | "uploading" | "stored" | "error";

interface Props {
  attemptId: string;
  questionId: string;
  onStored: (fileRef: string, filename: string) => void;
  existingName?: string | null;
  disabled?: boolean;
}

export default function AnswerFileUpload({
  attemptId,
  questionId,
  onStored,
  existingName,
  disabled,
}: Props) {
  const [phase, setPhase] = useState<Phase>(existingName ? "stored" : "idle");
  const [name, setName] = useState<string | null>(existingName ?? null);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const choose = useCallback(
    async (file: File | undefined) => {
      if (!file) return;
      setError(null);

      if (file.size === 0) {
        setPhase("error");
        setError("That file is empty.");
        return;
      }
      if (file.size > MAX_BYTES) {
        setPhase("error");
        setError(
          `${file.name} is ${Math.round(file.size / (1024 * 1024))} MB, over the ` +
            `${Math.round(MAX_BYTES / (1024 * 1024))} MB limit.`,
        );
        return;
      }

      setPhase("uploading");
      try {
        const stored = await uploadAnswerFile(attemptId, questionId, file);
        setName(stored.filename ?? file.name);
        onStored(stored.file_ref, stored.filename ?? file.name);
        setPhase("stored");
      } catch (err: unknown) {
        setPhase("error");
        // The server's own message names the accepted types and the cap,
        // which is more use than anything invented here.
        const detail = (err as { response?: { data?: { detail?: string } } })?.response
          ?.data?.detail;
        setError(detail ?? "That file could not be uploaded. Try again.");
      }
    },
    [attemptId, questionId, onStored],
  );

  return (
    <div className="rounded-[var(--radius-panel)] border border-[var(--border)] p-4">
      <input
        ref={input}
        type="file"
        accept={ACCEPT}
        className="hidden"
        data-testid="answer-file-input"
        onChange={(e) => void choose(e.target.files?.[0])}
      />

      <div className="flex flex-wrap items-center gap-3">
        <Button
          onClick={() => input.current?.click()}
          disabled={disabled}
          loading={phase === "uploading"}
          leftIcon={
            phase === "stored" ? <RotateCcw size={16} aria-hidden /> : <Paperclip size={16} aria-hidden />
          }
        >
          {phase === "stored" ? "Replace file" : "Choose a file"}
        </Button>

        {phase === "uploading" && (
          <span role="status" className="text-sm text-[var(--text-muted)]">
            Uploading…
          </span>
        )}

        {phase === "stored" && name && (
          <span role="status" className="text-sm text-[var(--text-muted)]">
            Uploaded: {name}
          </span>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-[var(--danger)]">
          {error}
        </p>
      )}

      <p className="mt-3 text-xs text-[var(--text-muted)]">
        PDF, zip, image or plain text, up to {Math.round(MAX_BYTES / (1024 * 1024))} MB.
        A person reads this — it is not auto-scored.
      </p>
    </div>
  );
}
