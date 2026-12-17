/**
 * ThemeToggle — compact sun/moon switch with a smooth icon crossfade.
 * Location: frontend/src/theme/ThemeToggle.tsx
 *
 * The crossfade in that sentence was aspirational until recently. Both icons
 * cross-faded by swapping `opacity-0` for `opacity-100` over a transition
 * list that named `background-color, border-color, color, box-shadow,
 * transform` — so the rotate and the scale animated and the opacity, the one
 * property the word "crossfade" refers to, snapped. `opacity` is in the list
 * now, and the durations are tokens rather than Tailwind's own scale.
 */

import { Moon, Sun } from "lucide-react";
import { useTheme } from "./ThemeProvider";

export default function ThemeToggle({ className = "" }: { className?: string }) {
  const { resolved, toggle } = useTheme();
  const isDark = resolved === "dark";

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={`Switch to ${isDark ? "light" : "dark"} mode`}
      title={`Switch to ${isDark ? "light" : "dark"} mode`}
      className={`relative inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] text-[var(--text-secondary)] transition-[background-color,border-color,color,box-shadow,transform] duration-[var(--dur-base)] ease-[var(--ease-out)] hover:bg-[var(--surface-3)] hover:text-[var(--text)] active:scale-95 ${className}`}
    >
      <Sun
        size={16}
        className={`absolute transition-[opacity,transform] duration-[var(--dur-slow)] ease-[var(--ease-out)] ${
          isDark ? "rotate-90 scale-0 opacity-0" : "rotate-0 scale-100 opacity-100"
        }`}
      />
      <Moon
        size={16}
        className={`absolute transition-[opacity,transform] duration-[var(--dur-slow)] ease-[var(--ease-out)] ${
          isDark ? "rotate-0 scale-100 opacity-100" : "-rotate-90 scale-0 opacity-0"
        }`}
      />
    </button>
  );
}
