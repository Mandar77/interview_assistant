/**
 * UI primitives — the component library.
 * Location: frontend/src/ui/index.tsx
 *
 * One cohesive, token-driven set used across every screen. Import as:
 *   import { Button, Card, Input, Badge, EmptyState } from "../ui";
 *
 * Everything references the tokens in styles/tokens.css, so both themes work
 * with no per-component theme logic.
 *
 * Three rules hold across every interactive component here:
 *
 *  - Transitions name their properties. `transition-[background-color,border-color,color,box-shadow,transform]` animates layout-
 *    driving properties too, which forces paint and defeats compositing.
 *  - Press and lift effects are gated behind `@media (hover: hover)`. On a
 *    touch screen a hover style sticks after the tap, and a press scale fights
 *    scroll momentum.
 *  - Disabled is a colour, not an opacity. Fading the amber accent to 45% over
 *    the dark housing blends it toward olive; the disabled tokens desaturate
 *    instead.
 */

import {
  forwardRef,
  type ButtonHTMLAttributes,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type LabelHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { Loader2, X } from "lucide-react";
import { cn } from "../lib/utils";

/* ───────────────────────── Button ───────────────────────── */
type BtnVariant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
type BtnSize = "sm" | "md" | "lg" | "icon";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: BtnVariant;
  size?: BtnSize;
  loading?: boolean;
  /**
   * 0–100 while `loading`: the button grows a rail along its bottom edge.
   *
   * Omitted or `null` means the wait has no measurable progress, and the
   * spinner alone says so. Most waits in this app are of that kind — a model
   * generating questions, a rubric being scored — and a bar that invents a
   * number for them is a lie told in a reassuring voice. Only the two
   * uploads know how far along they are, so only they pass this.
   */
  progress?: number | null;
  leftIcon?: ReactNode;
  rightIcon?: ReactNode;
}

const btnBase = cn(
  "relative inline-flex cursor-pointer select-none items-center justify-center gap-2 whitespace-nowrap font-medium",
  "rounded-[var(--radius-control)]",
  "transition-[background-color,border-color,color,box-shadow,transform] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
  // Disabled uses real colours so the hue does not muddy, and keeps a
  // not-allowed cursor rather than silently swallowing pointer events.
  "disabled:cursor-not-allowed disabled:shadow-none",
  "disabled:border-[var(--disabled-border)] disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]",
  "press"
);

const btnVariants: Record<BtnVariant, string> = {
  primary:
    "bg-[var(--accent)] text-[var(--accent-contrast)] border border-transparent shadow-[var(--shadow-sm)] " +
    "hover:bg-[var(--accent-hover)] active:bg-[var(--accent-active)]",
  secondary:
    "bg-[var(--surface)] text-[var(--text)] border border-[var(--border)] shadow-[var(--shadow-sm)] " +
    "hover:bg-[var(--surface-3)] hover:border-[var(--border-strong)]",
  ghost:
    "bg-transparent text-[var(--text-secondary)] border border-transparent " +
    "hover:bg-[var(--surface-3)] hover:text-[var(--text)]",
  subtle:
    "bg-[var(--accent-soft)] text-[var(--accent-on-soft)] border border-transparent " +
    "hover:bg-[var(--accent)] hover:text-[var(--accent-contrast)]",
  danger:
    "bg-[var(--error)] text-[var(--accent-contrast)] border border-transparent shadow-[var(--shadow-sm)] " +
    "hover:brightness-110",
};

/*
  The progress rail, per variant.

  A rail along the bottom edge rather than a fill behind the label. A fill
  reads better in a mockup, and it puts the label over two different
  backgrounds at once — the filled part and the unfilled part — so its
  contrast is whatever the boundary happens to be sitting under. This file
  measures contrast rather than assuming it, and there is no honest way to
  measure a label that sits on two colours. The rail sits beside the text
  instead of under it, and only has to clear 3:1 as a non-text indicator:
  --accent-contrast on --accent is 4.56:1, --accent on --surface the same.
*/
const btnProgressRail: Record<BtnVariant, string> = {
  primary: "bg-[var(--accent-contrast)]",
  danger: "bg-[var(--accent-contrast)]",
  secondary: "bg-[var(--accent)]",
  ghost: "bg-[var(--accent)]",
  subtle: "bg-[var(--accent)]",
};

const btnSizes: Record<BtnSize, string> = {
  sm: "h-8 px-3 text-sm",
  md: "h-9.5 px-4 text-base",
  lg: "h-11 px-5 text-md",
  icon: "h-9 w-9 p-0",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      variant = "primary",
      size = "md",
      loading,
      progress,
      leftIcon,
      rightIcon,
      className,
      children,
      disabled,
      ...props
    },
    ref
  ) => {
    const showRail = !!loading && progress != null && Number.isFinite(progress);
    const pct = showRail ? Math.max(0, Math.min(100, progress as number)) : 0;
    return (
      <button
        ref={ref}
        disabled={disabled || loading}
        // Tells assistive tech the control is working rather than broken.
        // The percentage is not announced from here: a button cannot carry
        // progressbar semantics, and the caller states it in a live region
        // next to the button, where it can be read without stealing focus.
        aria-busy={loading || undefined}
        className={cn(btnBase, btnVariants[variant], btnSizes[size], className)}
        {...props}
      >
        {showRail && (
          <span
            aria-hidden
            data-testid="button-progress"
            className={cn(
              "absolute bottom-0 left-0 h-[3px] rounded-[var(--radius-pill)]",
              "transition-[width] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
              btnProgressRail[variant]
            )}
            style={{ width: `${pct}%` }}
          />
        )}
        {loading && <Loader2 className="animate-spin" size={size === "sm" ? 14 : 16} aria-hidden />}
        {!loading && leftIcon}
        {children}
        {!loading && rightIcon}
      </button>
    );
  }
);
Button.displayName = "Button";

/* ───────────────────────── Card ───────────────────────── */
export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  interactive?: boolean;
  elevated?: boolean;
}
export function Card({ interactive, elevated, className, children, ...props }: CardProps) {
  return (
    <div
      className={cn(
        "rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)]",
        elevated ? "shadow-[var(--shadow-md)]" : "shadow-[var(--shadow-sm)]",
        interactive &&
          cn(
            "transition-[border-color,box-shadow,transform] duration-[var(--dur-base)] ease-[var(--ease-out)]",
            "hover:border-[var(--border-strong)] hover:shadow-[var(--shadow-md)]",
            // Lift only where a pointer can actually hover.
            "[@media(hover:hover)]:hover:-translate-y-0.5"
          ),
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
}
export function CardHeader({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("px-5 pb-3 pt-5", className)} {...props} />;
}
export function CardBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("px-5 py-4", className)} {...props} />;
}
export function CardTitle({ className, ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return <h3 className={cn("text-lg font-semibold text-[var(--text)]", className)} {...props} />;
}

/* ───────────────────────── Input / Textarea / Select ───────────────────────── */
const fieldBase = cn(
  "w-full rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface-2)]",
  "text-[var(--text)] placeholder:text-[var(--text-muted)]",
  "transition-[border-color,background-color,box-shadow] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
  "hover:border-[var(--border-strong)]",
  "focus:border-[var(--accent)] focus:bg-[var(--surface)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]",
  "disabled:cursor-not-allowed disabled:border-[var(--disabled-border)] disabled:bg-[var(--disabled-surface)] disabled:text-[var(--disabled-text)]",
  // An invalid field must not rely on colour alone, so callers pair this with
  // aria-invalid and a visible message.
  "aria-[invalid=true]:border-[var(--error)]"
);

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input ref={ref} className={cn(fieldBase, "h-9.5 px-3 text-base", className)} {...props} />
  )
);
Input.displayName = "Input";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(fieldBase, "resize-y px-3 py-2.5 text-base leading-relaxed", className)}
      {...props}
    />
  )
);
Textarea.displayName = "Textarea";

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, children, ...props }, ref) => (
    <select ref={ref} className={cn(fieldBase, "h-9.5 cursor-pointer px-3 text-base", className)} {...props}>
      {children}
    </select>
  )
);
Select.displayName = "Select";

/**
 * Typed as LabelHTMLAttributes, not HTMLAttributes.
 *
 * HTMLAttributes omits `htmlFor`, so `<Label htmlFor="email">` was a type
 * error -- on the one prop a label exists to carry. It worked at runtime,
 * because the spread forwards it either way, which made the failure mode worse
 * than a broken component: the obvious fix for the red squiggle is to delete
 * the prop, and deleting it silently severs the label from its input and
 * leaves the field unnamed for anyone using a screen reader.
 *
 * Found by the accessibility tests added alongside this -- `tsc` flagged it
 * the first time any code tried to associate a label with an input.
 */
export function Label({ className, ...props }: LabelHTMLAttributes<HTMLLabelElement>) {
  return (
    <label className={cn("mb-1.5 block text-sm font-medium text-[var(--text-secondary)]", className)} {...props} />
  );
}

/* ───────────────────────── Badge ───────────────────────── */
type BadgeTone = "neutral" | "accent" | "success" | "warning" | "error" | "info";
const badgeTones: Record<BadgeTone, string> = {
  neutral: "bg-[var(--surface-3)] text-[var(--text-secondary)] border-[var(--border)]",
  accent: "bg-[var(--accent-soft)] text-[var(--accent-on-soft)] border-transparent",
  success: "bg-[var(--success-soft)] text-[var(--success)] border-transparent",
  warning: "bg-[var(--warning-soft)] text-[var(--warning)] border-transparent",
  error: "bg-[var(--error-soft)] text-[var(--error)] border-transparent",
  info: "bg-[var(--info-soft)] text-[var(--info)] border-transparent",
};
export function Badge({
  tone = "neutral",
  className,
  children,
  dot,
}: {
  tone?: BadgeTone;
  className?: string;
  children: ReactNode;
  dot?: boolean;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-[var(--radius-pill)] border px-2.5 py-0.5 text-xs font-medium",
        badgeTones[tone],
        className
      )}
    >
      {dot && <span className="h-1.5 w-1.5 rounded-[var(--radius-pill)] bg-current" aria-hidden />}
      {children}
    </span>
  );
}

/* ───────────────────────── Switch ───────────────────────── */
/**
 * The knob of a toggle.
 *
 * Presentational only. It renders `aria-hidden` and takes no handlers,
 * because the state and the accessible name belong on the focusable control
 * that wraps it -- a `role="switch"` on a span inside a button nests one
 * interactive control in another and announces the same name twice, which
 * this codebase has already had to unpick once.
 *
 * Movement is a transform (see `.switch-knob` in index.css). Three copies of
 * this markup previously moved the knob by swapping `left-0.5` for `left-4`
 * while naming `transform` in the transition list, so nothing animated.
 */
export function Switch({ on, className }: { on: boolean; className?: string }) {
  // Which way the knob last travelled, so the throw plays on a change and not
  // on first paint. This is React's documented "adjusting state when a prop
  // changes" pattern: the extra render happens before the browser paints, so
  // there is no flash, and unlike a ref written during render it is safe
  // under StrictMode's double invocation.
  const [seen, setSeen] = useState(on);
  const [direction, setDirection] = useState<"on" | "off" | undefined>(undefined);
  if (seen !== on) {
    setSeen(on);
    setDirection(on ? "on" : "off");
  }

  return (
    <span
      aria-hidden
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-[var(--radius-pill)]",
        "transition-[background-color] duration-[var(--dur-fast)] ease-[var(--ease-out)]",
        on ? "bg-[var(--accent)]" : "bg-[var(--surface-3)]",
        className
      )}
    >
      <span
        className="switch-knob absolute left-0.5 top-0.5 h-4 w-4 rounded-[var(--radius-pill)] bg-white shadow"
        data-on={on ? "true" : "false"}
        data-animate={direction}
      />
    </span>
  );
}

/* ───────────────────────── Meter ───────────────────────── */
export interface MeterProps {
  /** 0–100. Clamped, and a non-finite value reads as empty rather than NaN. */
  value: number;
  /** CSS colour for the fill, for the bars whose tone is computed per score. */
  tone?: string;
  /** Classes for the fill, for the bars whose tone is a token. */
  fillClassName?: string;
  /** Classes for the track — height and spacing live here. */
  className?: string;
  /** Lands on the fill, which is the element carrying the width. */
  testId?: string;
}

/**
 * A score or progress rail.
 *
 * Decorative: every caller states the number in text beside the bar, so this
 * is hidden from assistive tech rather than given a `meter` role that would
 * announce the same value twice.
 *
 * Six copies of this markup existed before, four of which declared a 500ms or
 * 700ms transition over `background-color, border-color, color, box-shadow,
 * transform` while the only property that ever changed was `width`. They
 * animated nothing, at a duration nobody could have observed. The growth is
 * now a composited scale and the durations are tokens.
 */
export function Meter({ value, tone, fillClassName, className, testId }: MeterProps) {
  const pct = Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0;
  return (
    <div
      aria-hidden
      className={cn("overflow-hidden rounded-[var(--radius-pill)] bg-[var(--surface-3)]", className)}
    >
      <div
        data-testid={testId}
        className={cn("meter-fill h-full rounded-[var(--radius-pill)]", fillClassName)}
        style={{ width: `${pct}%`, ...(tone ? { background: tone } : null) }}
      />
    </div>
  );
}

/* ───────────────────────── Spinner / Skeleton ───────────────────────── */
export function Spinner({ size = 20, className = "" }: { size?: number; className?: string }) {
  return <Loader2 className={cn("animate-spin text-[var(--accent)]", className)} size={size} aria-hidden />;
}
export function Skeleton({ className }: { className?: string }) {
  // A skeleton is a visual placeholder; the content that replaces it is what
  // should be announced, so it is hidden from assistive tech.
  return <div className={cn("skeleton rounded-[var(--radius-control)]", className)} aria-hidden />;
}
export function PageLoader({ label = "Loading…" }: { label?: string }) {
  return (
    <div
      className="flex min-h-[60vh] flex-col items-center justify-center gap-4 animate-fade-in"
      role="status"
      aria-live="polite"
    >
      <Spinner size={28} />
      <p className="text-sm text-[var(--text-muted)]">{label}</p>
    </div>
  );
}

/* ───────────────────────── EmptyState ───────────────────────── */
export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-[var(--radius-panel)] border border-dashed border-[var(--border-strong)] bg-[var(--surface-2)] px-8 py-16 text-center animate-fade-in">
      {icon && (
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-[var(--radius-control)] bg-[var(--surface-3)] text-[var(--text-muted)]">
          {icon}
        </div>
      )}
      <h3 className="text-lg font-semibold text-[var(--text)]">{title}</h3>
      {description && <p className="measure mt-1.5 text-sm text-[var(--text-muted)]">{description}</p>}
      {action && <div className="mt-6">{action}</div>}
    </div>
  );
}

/* ───────────────────────── ErrorState ───────────────────────── */
export function ErrorState({
  title = "Something went wrong",
  description,
  action,
}: {
  title?: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center rounded-[var(--radius-panel)] border border-[var(--error)] bg-[var(--error-soft)] px-8 py-12 text-center"
    >
      <h3 className="text-lg font-semibold text-[var(--error)]">{title}</h3>
      {description && <p className="measure mt-1.5 text-sm text-[var(--text-secondary)]">{description}</p>}
      {action && <div className="mt-6">{action}</div>}
    </div>
  );
}

/* ───────────────────────── Modal ───────────────────────── */
export function Modal({
  open,
  onClose,
  title,
  children,
  footer,
  size = "md",
}: {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg";
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const restoreTo = useRef<HTMLElement | null>(null);
  // role="dialog" with no accessible name announces as "dialog" and nothing
  // else. The title is right there; it only needed wiring up.
  const titleId = useId();

  // Escape closes, focus moves into the panel on open and returns to the
  // trigger on close, and Tab stays inside. Without this a keyboard user tabs
  // straight out of an open dialog into the page behind it.
  useEffect(() => {
    if (!open) return;

    restoreTo.current = document.activeElement as HTMLElement | null;
    panelRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;

      const focusable = panelRef.current.querySelectorAll<HTMLElement>(
        'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      restoreTo.current?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;
  const maxW = { sm: "max-w-sm", md: "max-w-lg", lg: "max-w-2xl" }[size];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 animate-fade-in"
      style={{ background: "var(--overlay)", backdropFilter: "blur(2px)" }}
      onClick={onClose}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        tabIndex={-1}
        className={cn(
          "w-full rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-lg)] animate-scale-in focus:outline-none",
          maxW
        )}
        onClick={(e) => e.stopPropagation()}
      >
        {title && (
          <div className="flex items-center justify-between border-b border-[var(--border)] px-6 py-4">
            <h2 id={titleId} className="text-lg font-semibold text-[var(--text)]">
              {title}
            </h2>
            <button
              onClick={onClose}
              aria-label="Close dialog"
              className="rounded-[var(--radius-control)] p-1 text-[var(--text-muted)] transition-[background-color,color] duration-[var(--dur-fast)] ease-[var(--ease-out)] hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
            >
              <X size={16} aria-hidden />
            </button>
          </div>
        )}
        <div className="px-6 py-5">{children}</div>
        {footer && (
          <div className="flex justify-end gap-3 border-t border-[var(--border)] px-6 py-4">{footer}</div>
        )}
      </div>
    </div>
  );
}

/* ───────────────────────── Section heading ───────────────────────── */
export function SectionTitle({ children, hint }: { children: ReactNode; hint?: ReactNode }) {
  return (
    <div className="mb-4 flex items-end justify-between">
      <h2 className="text-xl font-semibold text-[var(--text)]">{children}</h2>
      {hint && <span className="text-sm text-[var(--text-muted)]">{hint}</span>}
    </div>
  );
}
