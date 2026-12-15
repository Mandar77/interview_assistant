/**
 * RecordingPlayer — hear the answer a reviewer is reading.
 * Location: frontend/src/components/RecordingPlayer.tsx
 *
 * The transcript is the artifact a score is built from; this is the one that
 * says whether the person actually said it. That distinction is the whole
 * reason to keep audio on a tier this small, and it matters most on the
 * answers a reviewer is least sure about.
 *
 * Loaded on demand rather than with the drawer. A reviewer opening a
 * candidate is not necessarily going to listen to anything, and fetching
 * every answer's audio up front would pull megabytes through a 512 MB
 * instance to be thrown away unheard.
 */

import { useEffect, useRef, useState } from "react";
import { Play } from "lucide-react";

import { fetchPlayback } from "../api/recordings";
import { Button } from "../ui";

interface Props {
  attemptId: string;
  questionId: string;
}

type State = "idle" | "loading" | "ready" | "absent" | "error";

export default function RecordingPlayer({ attemptId, questionId }: Props) {
  const [state, setState] = useState<State>("idle");
  const [url, setUrl] = useState<string | null>(null);
  const releaseRef = useRef<(() => void) | null>(null);

  // A streamed recording arrives as an object URL, which pins the whole blob
  // in memory until it is revoked. A drawer a reviewer opens and closes all
  // afternoon would otherwise accumulate them.
  useEffect(() => () => releaseRef.current?.(), []);

  const load = async () => {
    setState("loading");
    try {
      const playback = await fetchPlayback(attemptId, questionId);
      releaseRef.current?.();
      releaseRef.current = playback.release;
      setUrl(playback.url);
      setState("ready");
    } catch (err: unknown) {
      // 404 is the ordinary case -- plenty of answers were typed, and an
      // answer with no audio is not an error to apologise for.
      const status = (err as { response?: { status?: number } })?.response?.status;
      setState(status === 404 ? "absent" : "error");
    }
  };

  if (state === "absent") {
    return (
      <p className="mt-1 text-xs text-[var(--text-muted)]">No recording for this answer.</p>
    );
  }

  if (state === "error") {
    return (
      <p role="alert" className="mt-1 text-xs text-[var(--danger)]">
        The recording could not be loaded.
      </p>
    );
  }

  if (state === "ready" && url) {
    return (
      // eslint-disable-next-line jsx-a11y/media-has-caption
      <audio
        className="mt-2 w-full"
        controls
        autoPlay
        src={url}
        data-testid={`playback-${questionId}`}
      />
    );
  }

  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={load}
      loading={state === "loading"}
      leftIcon={<Play size={14} aria-hidden />}
      className="mt-1"
    >
      Play answer
    </Button>
  );
}
