/**
 * SegmentedControl — one choice from a few, with the selection that moves.
 * Location: frontend/src/ui/SegmentedControl.tsx
 *
 * Replaces two hand-rolled copies: the assistant's Ask/Plan/Agent switch and
 * the difficulty picker on the home page. Both painted the selection by
 * swapping a background colour onto whichever button was active, so nothing
 * said the selection had *moved* — one pill blinked out and another blinked
 * in, which is a different event from the one that happened.
 *
 * The indicator is one element that slides. It is measured from the active
 * button rather than computed from an index, because the segments are not
 * equal width once their labels differ, and a ResizeObserver repeats the
 * measurement: a web font landing after first paint changes every label's
 * width, and an indicator positioned once would sit slightly wrong for the
 * rest of the session.
 *
 * NOT used for the top navigation. A pill gliding between nav items is a
 * second motion competing with the whole page replacing itself underneath
 * it, and the two arrive out of step however they are tuned.
 *
 * The lead edge does not stretch ahead of the trailing one. Over the ~60px
 * these controls span, at 200ms, an elastic leading edge reads as a
 * rendering fault rather than as momentum.
 *
 * Accessibility: a radiogroup, because that is what this is — one choice
 * from a set. The difficulty picker previously carried no state attribute at
 * all, so a screen reader announced three identical buttons with no way to
 * tell which was chosen.
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { cn } from "../lib/utils";

export interface SegmentedOption<T extends string> {
  value: T;
  label: ReactNode;
  /** Announced in place of the label when the label is an icon or too terse. */
  srLabel?: string;
}

export interface SegmentedControlProps<T extends string> {
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  /** Names the group. Required: an unnamed radiogroup announces as nothing. */
  label: string;
  className?: string;
}

export default function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  label,
  className,
}: SegmentedControlProps<T>) {
  const track = useRef<HTMLDivElement>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const [box, setBox] = useState<{ left: number; width: number } | null>(null);

  const measure = useCallback(() => {
    const el = buttons.current.get(value);
    if (!el) return;
    setBox({ left: el.offsetLeft, width: el.offsetWidth });
  }, [value]);

  // Layout effect, not effect: the indicator is positioned from a
  // measurement, and doing that after paint shows it in the old place for a
  // frame on first render.
  useLayoutEffect(measure, [measure]);

  useEffect(() => {
    // jsdom has no ResizeObserver and every browser does. Guarded rather
    // than polyfilled in the test setup: a polyfill here would mean the
    // tests exercise the shim instead of the branch that ships.
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    if (track.current) observer.observe(track.current);
    return () => observer.disconnect();
  }, [measure]);

  return (
    <div
      ref={track}
      role="radiogroup"
      aria-label={label}
      className={cn(
        "relative flex gap-1 rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface-2)] p-1",
        className
      )}
    >
      {/*
        Hidden until measured. Rendering it at 0,0 first puts a pill in the
        left margin for one frame on every mount.
      */}
      {box && (
        <span
          aria-hidden
          data-testid="segmented-indicator"
          className={cn(
            "absolute bottom-1 top-1 rounded-[var(--radius-control)] bg-[var(--surface)] shadow-[var(--shadow-sm)]",
            "transition-[transform,width] duration-[var(--dur-base)] ease-[var(--ease-out)]"
          )}
          style={{ transform: `translateX(${box.left - 4}px)`, width: box.width }}
        />
      )}

      {options.map((option) => {
        const selected = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={option.srLabel}
            data-value={option.value}
            ref={(el) => {
              if (el) buttons.current.set(option.value, el);
              else buttons.current.delete(option.value);
            }}
            onClick={() => onChange(option.value)}
            className={cn(
              "relative flex-1 rounded-[var(--radius-control)] py-1.5 text-sm font-medium",
              "transition-[color] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
              "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
              selected
                ? "text-[var(--text)]"
                : "text-[var(--text-muted)] hover:text-[var(--text)]"
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
