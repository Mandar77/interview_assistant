/**
 * AnswerFileLink — the reviewer's end of a file-upload answer.
 * Location: frontend/src/components/AnswerFileLink.tsx
 *
 * A file-upload question is scored by a person, so the only thing the panel
 * owes a reviewer is the file itself. Fetched on demand rather than with the
 * drawer: most answers in an assessment are not files, and pulling every
 * attachment through a 512 MB instance to be thrown away unopened is the
 * cost this avoids.
 *
 * Sibling of RecordingPlayer, and separate for a reason: that one plays
 * audio in place, this one hands over a download. Merging them would mean a
 * flag that decides what the component is.
 */

import { useEffect, useRef, useState } from "react";
import { Download } from "lucide-react";

import { fetchPlayback } from "../api/recordings";
import { Button } from "../ui";

interface Props {
  attemptId: string;
  questionId: string;
  filename?: string | null;
}

type State = "idle" | "loading" | "ready" | "absent" | "error";

export default function AnswerFileLink({ attemptId, questionId, filename }: Props) {
  const [state, setState] = useState<State>("idle");
  const [url, setUrl] = useState<string | null>(null);
  const release = useRef<(() => void) | null>(null);

  // A streamed file arrives as an object URL, which pins the whole thing in
  // memory until revoked. A reviewer working a queue would accumulate one
  // per candidate.
  useEffect(() => () => release.current?.(), []);

  const load = async () => {
    setState("loading");
    try {
      const playback = await fetchPlayback(attemptId, questionId);
      release.current?.();
      release.current = playback.release;
      setUrl(playback.url);
      setState("ready");
    } catch (err: unknown) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      setState(status === 404 ? "absent" : "error");
    }
  };

  if (state === "absent") {
    return <p className="mt-1 text-xs text-[var(--text-muted)]">Nothing was uploaded.</p>;
  }
  if (state === "error") {
    return (
      <p role="alert" className="mt-1 text-xs text-[var(--danger)]">
        The file could not be loaded.
      </p>
    );
  }
  if (state === "ready" && url) {
    return (
      <a
        href={url}
        download={filename ?? "answer"}
        data-testid={`download-${questionId}`}
        className="mt-1 inline-flex items-center gap-1.5 text-sm text-[var(--accent)] underline"
      >
        <Download size={14} aria-hidden />
        {filename ?? "Download the file"}
      </a>
    );
  }

  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={load}
      loading={state === "loading"}
      leftIcon={<Download size={14} aria-hidden />}
      className="mt-1"
    >
      Get the file
    </Button>
  );
}
