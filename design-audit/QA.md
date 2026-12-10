# QA pass — Phase 7

Run against the **built** bundle (`vite preview`), with the frontend talking to
the live Render backend, so this reflects what ships rather than what the dev
server happens to do.

## Matrix

Home page, three widths × both themes. Screenshots in [`after/`](after/).

| | 375 (mobile) | 768 (tablet) | 1440 (desktop) |
|---|---|---|---|
| Light | ✅ | ✅ | ✅ |
| Dark | ✅ | ✅ | ✅ |

No horizontal overflow at any width in either theme
(`scrollWidth > clientWidth` false in all six). Header 64px throughout.

## Measured, not eyeballed

| Check | Method | Result |
|---|---|---|
| Text contrast | WCAG 2.x ratio on every rendered text node, translucent layers composited, large-text threshold by computed size+weight | **0 failures**, both themes (see correction below) |
| Border radii | distinct computed `border-radius` per route | only `{4px, 10px, 999px}` |
| Literal radii in the bundle | `grep border-radius:<number>` in the built CSS | **none** — every corner resolves through a token |
| Transitions | computed duration + property | `0.15s / 0.2s / 0.3s`, named properties, 0 transitioning `all` |
| Reduced motion | `@media (prefers-reduced-motion: reduce)` in built CSS | present and correct |
| Console | `/`, `/login`, `/signup`, `/progress`, `/audio-test`, `/employer`, `/workspace` | **0 errors** |
| Auth guards | unauthenticated `/employer`, `/workspace` | both redirect to `/login` |
| Feature gating | backend reports `oa_questions: false` | Coding (OA) hidden, with copy explaining why |

### Correction: the first method had a blind spot

The original run reported 0 failures and was wrong. Lighthouse later found two
real ones, both accent-coloured text on `--accent-soft`, measuring 4.02:1
against a 4.5 requirement.

The script walked up from each text node to the nearest ancestor with a
**non-transparent** background and measured against that. `--accent-soft` is
`oklch(... / 0.10)` — translucent — so the walk skipped straight past it to the
opaque white surface beneath and measured a combination that never appears on
screen.

The method now composites every translucent layer down to an opaque base
before measuring, which reproduces Lighthouse's `#f5f0e6` for that background
exactly. A `--accent-on-soft` token at L=0.52 measures 4.93:1 there.

The general lesson, which is why this is recorded rather than quietly fixed: a
contrast audit that reports zero failures is only as trustworthy as its model
of what is actually behind the text.

### On measuring contrast

The first attempt reported 41 failures, every one at a ratio of exactly 1.00 —
which would mean invisible text on a page that was plainly readable. The cause
was the measurement, not the page: Chrome serializes computed colours in the
authored space, so `getComputedStyle(el).color` returns `oklch(0.965 0.004 250)`,
and pulling digits out of that string reads L, C and H as if they were R, G and
B. The fix is to let the browser convert: paint the colour into a 1×1 canvas and
read the pixel back as sRGB bytes. Re-measured that way, nothing fails.

A ratio of exactly 1.00 across unrelated elements is the tell. It means the
parser produced the same value for foreground and background, not that the
design collapsed.

## Fixed during this pass

**Header wordmark wrapped at 375px.** "Interview Assistant" broke onto two
lines, pushing the header taller than its `h-16`. Mark + wordmark + theme
toggle + two CTAs need roughly 420px; there are 375. The wordmark is now hidden
below `sm`, which is the rule the rest of the chrome already followed — the nav
hides below `md`, the user block below `sm`. The mark alone still identifies the
app and still navigates. Fixed in both headers: `ui/AppShell.tsx` and
`pages/HomePage.tsx` has its own.

## Not covered

- **Lighthouse** — the MCP server needs a Claude Code restart to attach.
- **InterviewRoom, ResultsDashboard and the employer/candidate pages** have had
  the token and radius sweep but not the visual pass at three widths; they need
  a live session or seeded data to reach a meaningful state.
- **Reduced motion** is verified as present in the built CSS, not by emulating
  the media query in a real browser.
