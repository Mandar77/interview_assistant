# Motion audit — Phase 6

Measured against the built preview (`vite preview`, production bundle), not the
dev server, so what is recorded here is what ships.

## The rule being enforced

Motion is tokenised in [`frontend/src/styles/tokens.css`](../frontend/src/styles/tokens.css).
Nothing in the app may hardcode a duration or an easing curve.

| Token | Value | Used for |
|---|---|---|
| `--dur-instant` | 100ms | press feedback |
| `--dur-fast` | 150ms | hover, focus |
| `--dur-base` | 200ms | the default |
| `--dur-slow` | 300ms | the UI ceiling |
| `--dur-modal` | 400ms | modals, drawers, sheets only |
| `--stagger` | 50ms | page-load reveal step |
| `--ease-out` | `cubic-bezier(0.23, 1, 0.32, 1)` | things entering or settling |
| `--ease-in-out` | `cubic-bezier(0.77, 0, 0.175, 1)` | looping / symmetric motion |
| `--ease-drawer` | `cubic-bezier(0.32, 0.72, 0, 1)` | drawers and sheets |

`--dur-modal` at 400ms is the one value above the 300ms ceiling. It is scoped to
full-surface transitions, where a 300ms modal reads as abrupt because the
distance travelled is much larger.

## What was measured

Computed styles, read from the live document rather than from source:

```js
// every transition's duration, deduplicated
[...document.querySelectorAll('*')]
  .map(e => getComputedStyle(e).transitionDuration)
  .filter(d => d !== '0s')
```

| Check | Result |
|---|---|
| Distinct transition durations | `0.15s`, `0.2s`, `0.3s` |
| Distinct animation durations | `0.2s`, `0.3s` |
| Anything above the 300ms ceiling | none |
| Elements actually transitioning `all` | **0** |
| `prefers-reduced-motion` block present in the shipped CSS | yes |

Every transition resolves to a token. No element transitions `all`.

## The 129 that were not a problem

An earlier pass of this audit ran:

```js
[...document.querySelectorAll('*')]
  .filter(e => getComputedStyle(e).transitionProperty === 'all').length
// → 129
```

and 129 looked like a finding. It is not. `all` is the *initial* value of
`transition-property` in CSS, so every element that has no transition at all
still reports it — paired with a `transition-duration` of `0s`, which means
nothing ever animates. The query was missing the duration filter. Re-run
correctly:

```js
[...document.querySelectorAll('*')].filter(e => {
  const s = getComputedStyle(e);
  return s.transitionProperty === 'all' && s.transitionDuration !== '0s';
}).length
// → 0
```

The lesson for anyone repeating this audit: `transitionProperty` alone proves
nothing. Only a non-zero `transitionDuration` means an element animates.

## Why `transition-all` is banned

Tailwind's `transition-all` animates every animatable property, including ones
that were never meant to move — `width`, `height`, `top`, and anything a layout
change touches. The result is layout thrash the author did not ask for, on the
compositor's slowest path. Every transition in the app therefore names its
properties, and the sweep across `src/` found no `transition-all` remaining:

| Property list | Occurrences |
|---|---|
| `background-color, border-color, color, box-shadow, transform` | 19 |
| `border-color, box-shadow, transform` | 1 |
| `border-color, background-color, box-shadow` | 1 |
| `background-color, color` | 1 |

The five-property list is the standard interactive-surface transition: it covers
hover, focus and press on buttons, inputs and cards without touching layout.

## Reduced motion

`@media (prefers-reduced-motion: reduce)` collapses entrance animations to
`0.01ms` rather than removing them, which keeps `animation-fill-mode: both`
applying final styles — an element animating from `opacity: 0` stays invisible
if its animation is removed outright. The looping shimmer is set to
`animation: none`, since a loop has no final state to preserve.
