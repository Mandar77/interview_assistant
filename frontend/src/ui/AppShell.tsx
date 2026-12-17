/**
 * AppShell — consistent chrome for authenticated portals (employer + candidate).
 * Location: frontend/src/ui/AppShell.tsx
 *
 * A slim sticky top bar with brand, primary nav, theme toggle, and the user
 * menu. Content sits in a centered, breathing container. Responsive: nav
 * collapses to icons on small screens.
 */

import { type ReactNode } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { cn } from "../lib/utils";
import ThemeToggle from "../theme/ThemeToggle";
import { useAuth } from "../auth/AuthContext";

export interface NavItem {
  label: string;
  to: string;
  icon?: ReactNode;
}

/**
 * The product mark.
 *
 * Was a ◆ glyph on an accent square -- a placeholder. Now the real icon.
 *
 * It is a full-bleed tile: the artwork's glow reaches 98% of the frame, so
 * there is no transparent margin to trim and no point rendering it any way
 * other than as an app icon. The backdrop baked into the PNG is #0c0f14,
 * within two points of the dark theme's --background (#0a0f13), so it
 * disappears into the header in dark mode and reads as a deliberate dark tile
 * in light mode -- which is how app icons behave everywhere else.
 *
 * Served at 96px for a 22-26px slot: 4x the largest use, crisp on retina, and
 * 14KB rather than the 198KB of the 512px PWA icon.
 *
 * Decorative by default. The wordmark beside it carries the accessible name,
 * and where that wordmark is hidden below `sm` the container supplies one --
 * so this never double-announces.
 */
export function BrandMark({ size = 24 }: { size?: number }) {
  return (
    <img
      src="/brand-mark.png"
      alt=""
      aria-hidden="true"
      width={size}
      height={size}
      // Explicit dimensions + a fixed box: the header must not reflow when the
      // image lands.
      style={{ width: size, height: size }}
      className="shrink-0 rounded-[var(--radius-control)]"
    />
  );
}

export default function AppShell({
  nav = [],
  title,
  children,
  maxWidth = "max-w-6xl",
}: {
  nav?: NavItem[];
  title?: string;
  children: ReactNode;
  maxWidth?: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, logout } = useAuth();

  return (
    <div className="min-h-screen bg-[var(--background)]">
      <header className="sticky top-0 z-40 border-b border-[var(--border)] glass">
        <div className={cn("mx-auto flex h-14 items-center gap-4 px-5", "max-w-7xl")}>
          {/* Brand */}
          <button
            onClick={() => navigate(user?.role === "candidate" ? "/workspace" : "/employer")}
            className="flex items-center gap-2.5 transition-opacity hover:opacity-80"
            aria-label="Interview Assistant"
          >
            <BrandMark />
            {/* At 375px the wordmark wrapped to two lines and pushed the header
                to 60px tall: mark + wordmark + toggle + two CTAs do not fit in
                375px. Hidden below sm, matching the nav (md) and the user block
                (sm); the mark alone still identifies and still navigates. */}
            <span className="hidden whitespace-nowrap text-base font-semibold tracking-tight text-[var(--text)] sm:inline">
              {title || "Interview Assistant"}
            </span>
          </button>

          {/* Primary nav */}
          <nav className="ml-2 hidden items-center gap-1 md:flex">
            {nav.map((item) => {
              const active = location.pathname === item.to;
              return (
                <button
                  key={item.to}
                  onClick={() => navigate(item.to)}
                  className={cn(
                    "flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-sm font-medium transition-colors",
                    active
                      ? "bg-[var(--surface-3)] text-[var(--text)]"
                      : "text-[var(--text-muted)] hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
                  )}
                >
                  {item.icon}
                  {item.label}
                </button>
              );
            })}
          </nav>

          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            {user && (
              <div className="flex items-center gap-2 pl-1">
                <div className="hidden text-right sm:block">
                  <p className="text-sm font-medium leading-tight text-[var(--text)]">
                    {user.full_name || user.username}
                  </p>
                  <p className="text-2xs uppercase tracking-wide text-[var(--text-muted)]">
                    {user.role.replace("_", " ")}
                  </p>
                </div>
                <div className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-pill)] bg-[var(--accent-soft)] text-sm font-semibold text-[var(--accent-on-soft)]">
                  {(user.username[0] || "?").toUpperCase()}
                </div>
                <button
                  onClick={() => navigate("/account")}
                  className="rounded-[var(--radius-control)] px-2.5 py-1.5 text-sm text-[var(--text-muted)] transition-[background-color,color] duration-[var(--dur-fast)] ease-[var(--ease-out)] hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
                >
                  Account
                </button>
                <button
                  onClick={logout}
                  className="rounded-[var(--radius-control)] px-2.5 py-1.5 text-sm text-[var(--text-muted)] transition-[background-color,color] duration-[var(--dur-fast)] ease-[var(--ease-out)] hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
                >
                  Sign out
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Mobile nav row */}
        {nav.length > 0 && (
          <nav className="flex items-center gap-1 overflow-x-auto border-t border-[var(--border)] px-3 py-2 md:hidden">
            {nav.map((item) => {
              const active = location.pathname === item.to;
              return (
                <button
                  key={item.to}
                  onClick={() => navigate(item.to)}
                  className={cn(
                    "flex shrink-0 items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-sm font-medium transition-colors",
                    active ? "bg-[var(--surface-3)] text-[var(--text)]" : "text-[var(--text-muted)]"
                  )}
                >
                  {item.icon}
                  {item.label}
                </button>
              );
            })}
          </nav>
        )}
      </header>

      <main className={cn("mx-auto px-5 py-8", maxWidth)}>{children}</main>
    </div>
  );
}
