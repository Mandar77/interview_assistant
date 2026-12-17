/**
 * useSkeletonHandoff — when a placeholder is worth showing at all.
 * Location: frontend/src/ui/useSkeletonHandoff.ts
 *
 * Seven screens render `loading ? <Skeleton/> : <content/>`. The problem
 * with that is not the swap, it is the flicker: most of these loads finish
 * in well under 150ms against a warm API, so what people actually see is a
 * grey block appearing and vanishing within three frames. That reads as a
 * glitch, and it is strictly worse than having shown nothing at all.
 *
 * So the placeholder is not shown immediately. It is shown only if the load
 * is still going after `delayMs`, and once shown it stays for at least
 * `minimumMs` — because a skeleton that appears at 160ms and leaves at 180ms
 * is the same flicker with extra steps.
 *
 * A hook rather than a wrapper component on purpose. A wrapper would have to
 * take the content as a render prop, because JSX evaluates children eagerly
 * and the content branch of these ternaries reads data that is still null
 * while loading. That means restructuring seven nested ternaries to gain a
 * crossfade. Most of these screens already bring their content in with
 * `stagger`, so the crossfade was the small half of this idea anyway; this
 * is the half that was worth the change.
 */

import { useEffect, useRef, useState } from "react";

/** How long a load may run before a placeholder is worth showing. */
export const SKELETON_DELAY_MS = 150;
/** How long a placeholder stays once shown, so it cannot flicker. */
export const SKELETON_MINIMUM_MS = 300;

export interface SkeletonHandoff {
  /** The content is not ready to be shown. */
  pending: boolean;
  /** The placeholder should be on screen. Only ever true while pending. */
  placeholder: boolean;
}

export function useSkeletonHandoff(
  loading: boolean,
  { delayMs = SKELETON_DELAY_MS, minimumMs = SKELETON_MINIMUM_MS } = {},
): SkeletonHandoff {
  const [placeholder, setPlaceholder] = useState(false);
  const [pending, setPending] = useState(loading);
  const shownAt = useRef<number | null>(null);

  // Loading started: arm the delay. Nothing is on screen until it fires.
  useEffect(() => {
    if (!loading) return;
    setPending(true);
    const timer = setTimeout(() => {
      shownAt.current = Date.now();
      setPlaceholder(true);
    }, delayMs);
    return () => clearTimeout(timer);
  }, [loading, delayMs]);

  // Loading finished: hand over, but not before the placeholder has had its
  // minimum on screen.
  useEffect(() => {
    if (loading) return;
    if (!placeholder) {
      shownAt.current = null;
      setPending(false);
      return;
    }
    const remaining = Math.max(0, minimumMs - (Date.now() - (shownAt.current ?? 0)));
    const timer = setTimeout(() => {
      shownAt.current = null;
      setPlaceholder(false);
      setPending(false);
    }, remaining);
    return () => clearTimeout(timer);
  }, [loading, placeholder, minimumMs]);

  // `pending &&` is not redundant. Nothing stops a caller rendering the
  // placeholder without checking pending first, and a stale timer can leave
  // the flag set after the handover — which is why removing the clearTimeout
  // above is an *equivalent* mutation today and would stop being one the
  // moment somebody wrote `handoff.placeholder && <Skeleton/>` on its own.
  // Enforcing the invariant here costs one `&&` and removes the trap.
  return { pending, placeholder: pending && placeholder };
}
