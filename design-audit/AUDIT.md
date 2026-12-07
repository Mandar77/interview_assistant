# UI Audit — Interview Assistant

Phase 1 of the UI refactor kit. **No code changed.** Evidence gathered from the
deployed build (`interview-assistant-8sl.pages.dev`) and the source tree.

Screenshots: `design-audit/before/home-{mobile,tablet,desktop}.png` (375 / 768 / 1280).

---

## Stack detected

| | |
|---|---|
| Framework | React 19.2 + TypeScript, Vite 7 |
| Router | react-router-dom 7 |
| Styling | Tailwind CSS v4 (`@theme inline`), single token layer in `src/index.css` |
| Components | Hand-rolled `src/ui/index.tsx` (Button, Card, Input, Badge…). **No shadcn** — no `components.json` |
| Icons | `lucide-react`, consistent |
| Fonts | Inter via Google Fonts CDN |
| Themes | Light + dark, class-driven on `<html>`, respects OS |
| Editor | `@monaco-editor/react` (OA only) |

---

## Slop tells found

Ordered by how much each one signals "AI-generated".

### 1. Inter is the only typeface — `src/index.css:166`

```css
--font-sans: "Inter", ui-sans-serif, system-ui, …;
```

The kit names Inter first in its banned list. There is no display face at all:
headline and body share one family, so hierarchy rests entirely on size and
weight. This is the single strongest tell on the page.

### 2. `Geist Mono` is declared but never loaded — `index.css:167` vs `index.html:14`

`--font-mono` asks for Geist Mono; `index.html` only fetches Inter. Every
monospace surface — scores, WPM, timers, the test-results panel — silently falls
back to whatever the OS supplies, so numeric UI looks different on every machine.

### 3. Fonts load from the Google CDN, render-blocking — `index.html:11-14`

Not self-hosted. Costs a preconnect + blocking stylesheet on first paint and
risks CLS as Inter swaps in. The kit wants self-hosted variable fonts.

### 4. No motion tokens exist

No `--ease-*`, `--dur-*` or `--stagger` anywhere in `index.css`. Every animation
is an ad-hoc Tailwind utility, so duration and easing are inconsistent by
construction and there is nothing to tune centrally.

### 5. `transition-all` used 23 times across 8 files

The kit forbids it outright: it animates every property including layout-driving
ones, which forces paint and defeats compositor-only animation.

### 6. The hero is the canonical AI template

Centered eyebrow pill → centered headline with an accent-coloured last word →
centered subcopy → centered card → **three identical icon feature cards**. The
kit calls out "centered hero + 3 icon feature cards + generic CTA band" as the
template to replace. Visible in all three screenshots.

### 7. Five radii, no philosophy — `index.css:64-68`

`--radius-xs/sm/md/lg/xl`. The kit asks for at most three with a stated rule
(e.g. controls / cards / pills).

### 8. Colours are hex, not OKLCH

The whole token layer is hex. The kit asks for OKLCH so the neutral ramp can be
tinted toward the accent and lightness steps stay perceptually even.

### 9. Hardcoded Tailwind palette colours survive in places

`bg-gray-900` ×3, `text-green-800`, `text-blue-800`, `border-blue-600`,
`bg-red-900`. Mostly in `src/components/ui/*` — **which is dead code, imported
nowhere** — plus the `CameraPreview` video well.

### 10. Arbitrary pixel values

`h-[520px]`, `h-[72px]`, `h-[76px]`, `w-[1800px]` sit outside any spacing scale.

### 11. Footer claims the wrong stack — visible on the live site

"Built with FastAPI, Whisper, Ollama & React". The hosted tier runs **Gemini**
and **Groq Whisper**; Ollama is the self-hosted tier only. Wrong on a portfolio
piece a reader may check.

### 12. "Coding (OA)" flashes for ~53 ms on load

Measured. The option is rendered, then removed once `/api/v1/config` reports
`oa_questions: false`. Harmless in practice, but it is a visible flash of a
feature that does not exist on this deployment.

### 13. Header wraps badly at 375 px

"Interview Assistant" breaks to two lines against the theme toggle and two
buttons. See `before/home-mobile.png`.

---

## Already good — do not regress

These were fixed earlier in the project's history and the refactor must preserve
them:

- **Icons are one family** (lucide), no emoji-as-icons.
- **`prefers-reduced-motion` is honoured** globally in `index.css`.
- **`:focus-visible` ring** is defined once and applies to every interactive element.
- **Semantic token layer** already drives both themes from one set of names.
- **Status colours pass WCAG AA** in both themes (measured: 4.87–7.59:1). An
  earlier palette failed AA in light mode on all four; do not reintroduce
  saturated status colours.
- **Status colour is used for status only** — primary actions use the accent,
  not green.

---

## Not yet measured

Lighthouse and a performance trace are pending: the `chrome-devtools` MCP was
installed this session and needs a Claude Code restart before its tools can be
called. The numbers in this audit are from source inspection and the gstack
headless browser, both of which are verified above.
