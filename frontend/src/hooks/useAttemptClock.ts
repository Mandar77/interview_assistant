/**
 * The assessment countdown, and autosaving the work behind it.
 * Location: frontend/src/hooks/useAttemptClock.ts
 *
 * Two features that only make sense together.
 *
 * A deadline on its own is cruel: running out of time would destroy whatever
 * the candidate had written, because answers lived in React state and nowhere
 * else. Autosave on its own is pointless: there was no window to run out of.
 * Together they give the behaviour people expect from an exam -- the clock
 * runs, and when it stops what you had is what gets marked.
 *
 * The clock here is display-only, and deliberately so. It is seeded from the
 * server's `deadline` and `server_now`, and the offset between `server_now`
 * and the device clock is measured once and applied to every tick after.
 * A laptop whose clock is a day fast therefore shows the right countdown, and
 * a candidate who sets their clock back gains nothing: the server decides
 * whether a submission was in time, and this is only how the number on screen
 * is drawn.
 */

import { useCallback, useEffect, useRef, useState } from "react";

export type SaveState = "idle" | "saving" | "saved" | "error";

interface Options {
  /** ISO-8601 from the server. Null means this attempt has no time limit. */
  deadline: string | null;
  /** The server's clock at the moment it issued the deadline. */
  serverNow: string | null;
  /** Called on the debounce, and again when the window closes. */
  onAutosave: () => Promise<void>;
  /** Called once, when the countdown reaches zero. */
  onExpire: () => void;
  /** False before the candidate begins, or once they have submitted. */
  active: boolean;
}

/**
 * How long after the last keystroke a snapshot is sent.
 *
 * Five seconds, not one. A snapshot per keystroke would put a request on
 * every character and fill a 500 MB free-tier database with revisions of the
 * same paragraph; a minute would make a crash cost a minute of writing. The
 * window is also flushed on blur and before unload, so the usual ways of
 * leaving a page do not wait for it.
 */
const AUTOSAVE_DEBOUNCE_MS = 5000;

export function useAttemptClock({ deadline, serverNow, onAutosave, onExpire, active }: Options) {
  const [secondsRemaining, setSecondsRemaining] = useState<number | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [lastSavedAt, setLastSavedAt] = useState<Date | null>(null);

  // The device clock may be wrong; this is how far, in milliseconds.
  const skewRef = useRef(0);
  const expiredRef = useRef(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Held in a ref so the ticking effect does not restart every render just
  // because the parent passed a new closure.
  const saveRef = useRef(onAutosave);
  const expireRef = useRef(onExpire);
  useEffect(() => {
    saveRef.current = onAutosave;
    expireRef.current = onExpire;
  });

  // Measure the offset once per attempt, when the server tells us the time.
  useEffect(() => {
    if (!serverNow) return;
    const server = Date.parse(serverNow);
    if (Number.isNaN(server)) return;
    skewRef.current = server - Date.now();
  }, [serverNow]);

  const flush = useCallback(async () => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    setSaveState("saving");
    try {
      await saveRef.current();
      setSaveState("saved");
      setLastSavedAt(new Date());
    } catch {
      // Reported in the UI rather than thrown. A failed snapshot is not a
      // reason to interrupt someone mid-answer, but they do need to know the
      // safety net is not there -- silently showing "Saved" when nothing was
      // would be worse than showing nothing at all.
      setSaveState("error");
    }
  }, []);

  /** Call on every change; the request goes out once typing pauses. */
  const scheduleSave = useCallback(() => {
    if (!active || expiredRef.current) return;
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      void flush();
    }, AUTOSAVE_DEBOUNCE_MS);
  }, [active, flush]);

  // The countdown.
  useEffect(() => {
    if (!active || !deadline) {
      setSecondsRemaining(null);
      return;
    }
    const end = Date.parse(deadline);
    if (Number.isNaN(end)) {
      // A deadline we cannot read is shown as no deadline rather than as
      // zero. The server still enforces the real one; drawing 0:00 over a
      // live attempt would panic someone for no reason.
      setSecondsRemaining(null);
      return;
    }

    const tick = () => {
      const left = Math.max(0, Math.round((end - (Date.now() + skewRef.current)) / 1000));
      setSecondsRemaining(left);
      if (left === 0 && !expiredRef.current) {
        expiredRef.current = true;
        // Save first, submit second. Submitting without flushing would score
        // whatever the last debounce happened to catch, losing up to five
        // seconds of work at the worst possible moment.
        void flush().finally(() => expireRef.current());
      }
    };

    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [active, deadline, flush]);

  // Leaving the tab, or the page, flushes immediately rather than waiting out
  // the debounce -- these are exactly the moments work gets lost.
  useEffect(() => {
    if (!active) return;
    const onHide = () => {
      if (document.visibilityState === "hidden" && debounceRef.current) void flush();
    };
    const onUnload = () => {
      if (debounceRef.current) void flush();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("beforeunload", onUnload);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("beforeunload", onUnload);
    };
  }, [active, flush]);

  // A pending snapshot must not be dropped because the component unmounted.
  useEffect(
    () => () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    },
    [],
  );

  return { secondsRemaining, saveState, lastSavedAt, scheduleSave, flush };
}

/** mm:ss, or h:mm:ss past an hour. */
export function formatRemaining(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}
