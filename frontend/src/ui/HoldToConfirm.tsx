/**
 * HoldToConfirm — a destructive action you have to mean.
 * Location: frontend/src/ui/HoldToConfirm.tsx
 *
 * Press and hold and a rail fills. Let go early and it drains back and
 * nothing happens. The deliberate part is not the delay; it is that the
 * action is only taken on an input you cannot produce by accident.
 *
 * Imported directly rather than through the `ui` barrel, as AppShell and
 * ErrorBoundary are: this uses Button, Input, Label and Modal, so a
 * re-export from index.tsx would make the module graph circular.
 *
 * Three things a hold-to-confirm usually gets wrong, and what is done here:
 *
 * 1. KEYBOARD. A hold has no keyboard equivalent. Key repeat is not one: it
 *    is an OS setting, it varies by platform, and it is exactly the thing
 *    someone with a tremor has turned off. Enter or Space therefore opens a
 *    typed-confirmation dialog, which asks for a word. That is the same
 *    guarantee by other means -- an input you cannot produce by accident --
 *    and it is the path for anyone who cannot hold a button down at all.
 *
 * 2. ESCAPE. The pointer is deliberately NOT captured. With capture, sliding
 *    off the button and releasing still confirms, which removes the only
 *    escape route someone has once they realise mid-press. Leaving the
 *    button cancels, and so does the browser taking the gesture over for a
 *    scroll (pointercancel).
 *
 * 3. REDUCED MOTION. The fill is driven frame by frame from real elapsed
 *    time rather than by a CSS transition, and this is the one place in the
 *    app where that is the right choice. The global reduced-motion rule
 *    collapses every transition to 0.01ms, so a transition-driven fill would
 *    jump to full the instant the press began and sit there -- telling a
 *    reduced-motion user the action was complete when it had not started.
 *    The fill is a progress readout, not decoration. The drain-back IS
 *    decoration, so it is a transition, and collapsing that is correct.
 */

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";

import { Button, Input, Label, Modal } from "./index";
import { cn } from "../lib/utils";

/**
 * Long enough to be deliberate, short enough not to punish someone for an
 * action they meant. Below about 800ms a slipped click can still reach it;
 * past about 2s people let go believing the control is broken.
 */
export const DEFAULT_HOLD_MS = 1200;

export interface HoldToConfirmProps {
  /** Runs once the hold completes, or once the typed word matches. */
  onConfirm: () => void | Promise<void>;
  /** The button's label. Name the thing being destroyed. */
  children: ReactNode;
  /** What the dialog asks the keyboard path to type, compared case-insensitively. */
  confirmWord: string;
  /** What is about to happen, in a sentence. Shown in the dialog. */
  description: ReactNode;
  holdMs?: number;
  disabled?: boolean;
  /** Shown while onConfirm is running. */
  busyLabel?: string;
  className?: string;
}

export default function HoldToConfirm({
  onConfirm,
  children,
  confirmWord,
  description,
  holdMs = DEFAULT_HOLD_MS,
  disabled,
  busyLabel = "Working…",
  className,
}: HoldToConfirmProps) {
  const [phase, setPhase] = useState<"idle" | "holding" | "working">("idle");
  const [slipped, setSlipped] = useState(false);
  const [typing, setTyping] = useState(false);
  const [typed, setTyped] = useState("");

  const fill = useRef<HTMLSpanElement>(null);
  const frame = useRef<number | null>(null);
  const startedAt = useRef(0);
  const baseId = useId();

  const stopFrames = useCallback(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
  }, []);

  useEffect(() => stopFrames, [stopFrames]);

  const run = useCallback(async () => {
    setPhase("working");
    try {
      await onConfirm();
    } finally {
      setPhase("idle");
    }
  }, [onConfirm]);

  const beginHold = useCallback(() => {
    if (disabled || phase !== "idle") return;
    setSlipped(false);
    setPhase("holding");
    startedAt.current = performance.now();

    const tick = () => {
      const ratio = Math.min(1, (performance.now() - startedAt.current) / holdMs);
      const el = fill.current;
      if (el) {
        el.style.transition = "none";
        el.style.transform = `scaleX(${ratio})`;
      }
      if (ratio >= 1) {
        frame.current = null;
        void run();
        return;
      }
      frame.current = requestAnimationFrame(tick);
    };
    frame.current = requestAnimationFrame(tick);
  }, [disabled, phase, holdMs, run]);

  const endHold = useCallback(() => {
    // `working` means the hold already completed and fired. Leave it alone.
    if (phase !== "holding") return;
    stopFrames();
    // Hand the rail back to CSS, which drains it with a transition.
    const el = fill.current;
    if (el) {
      el.style.removeProperty("transition");
      el.style.removeProperty("transform");
    }
    setPhase("idle");
    // Say why nothing happened. Without this a short press is indistinguishable
    // from a dead button, and the next thing people try is pressing harder.
    setSlipped(true);
  }, [phase, stopFrames]);

  const closeDialog = useCallback(() => {
    setTyping(false);
    setTyped("");
  }, []);

  const matches = typed.trim().toLowerCase() === confirmWord.trim().toLowerCase();

  return (
    <div className={className}>
      <button
        type="button"
        disabled={disabled || phase === "working"}
        aria-busy={phase === "working" || undefined}
        aria-describedby={`${baseId}-hint`}
        onPointerDown={beginHold}
        onPointerUp={endHold}
        onPointerLeave={endHold}
        onPointerCancel={endHold}
        onKeyDown={(e) => {
          if (e.key !== "Enter" && e.key !== " ") return;
          // Swallow it, so the browser neither synthesises a click nor
          // scrolls the page behind the dialog that is about to open.
          e.preventDefault();
          if (!disabled && phase === "idle") setTyping(true);
        }}
        className={cn(
          "relative inline-flex h-9.5 cursor-pointer select-none items-center justify-center gap-2",
          "overflow-hidden whitespace-nowrap px-4 text-base font-medium",
          "rounded-[var(--radius-control)] border border-[var(--error)] bg-[var(--error-soft)] text-[var(--error)]",
          "transition-[background-color,border-color,color,box-shadow] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
          "hover:bg-[var(--error)] hover:text-[var(--accent-contrast)]",
          "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
          "disabled:cursor-not-allowed disabled:border-[var(--disabled-border)]",
          "disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]"
        )}
      >
        <span
          ref={fill}
          aria-hidden
          data-testid="hold-fill"
          className="hold-fill absolute inset-0 bg-[var(--error)] opacity-30"
        />
        <span className="relative">{phase === "working" ? busyLabel : children}</span>
      </button>

      <p id={`${baseId}-hint`} className="mt-1.5 text-xs text-[var(--text-muted)]">
        Press and hold to confirm, or press Enter to confirm by typing.
      </p>

      {/*
        Rendered whether or not there is anything to say. A live region added
        to the page at the same moment as its text is frequently not
        announced at all -- the screen reader has nothing to notice a change
        against. The reserved height also stops the panel jumping.
      */}
      <p
        role="status"
        aria-live="polite"
        className="mt-1 min-h-4 text-xs text-[var(--error)]"
      >
        {slipped ? "Not confirmed — keep holding until it fills." : ""}
      </p>

      <Modal
        open={typing}
        onClose={closeDialog}
        title="Confirm by typing"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={closeDialog}>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={!matches}
              onClick={() => {
                closeDialog();
                void run();
              }}
            >
              {children}
            </Button>
          </>
        }
      >
        <div className="flex gap-3">
          <AlertTriangle size={18} className="mt-0.5 shrink-0 text-[var(--error)]" aria-hidden />
          <div className="min-w-0 flex-1">
            <div className="text-sm leading-relaxed text-[var(--text-secondary)]">{description}</div>
            <Label htmlFor={`${baseId}-word`} className="mt-4 block">
              Type <span className="font-mono text-[var(--text)]">{confirmWord}</span> to confirm
            </Label>
            <Input
              id={`${baseId}-word`}
              value={typed}
              autoComplete="off"
              data-testid="hold-confirm-word"
              onChange={(e) => setTyped(e.target.value)}
              className="mt-1.5"
            />
          </div>
        </div>
      </Modal>
    </div>
  );
}
