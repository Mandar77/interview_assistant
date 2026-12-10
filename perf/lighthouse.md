# Lighthouse budgets

Why these thresholds, and why some are `warn` rather than `error`.

## Served by `vite preview`, not from the deployed site

Lighthouse starts the project's own preview server and audits that.

It used to use LHCI's `staticDistDir`, and two consecutive nightly runs failed
with `NO_FCP` — "the page did not paint any content" — on every attempt. A
completely blank page is what you get when the module script never executes,
and a bare static server that does not send a JavaScript content-type will do
exactly that. `vite preview` serves `Content-Type: text/javascript`, verified,
and the page renders.

The incidental benefit is that the audit now runs against the same server
configuration a developer sees locally, rather than against a third
environment that exists only inside Lighthouse. Auditing the deployed URL instead would measure Render's free-tier
cold start — up to 15 seconds — and report it as a frontend performance problem.
The frontend is on Cloudflare's edge and has nothing to do with that number.

It also means the audit runs on a pull request, before anything is deployed,
which is the point at which a regression is cheap to fix.

## What fails the build, and what only warns

| Assertion | Level | Reasoning |
|---|---|---|
| Accessibility ≥ 0.95 | **error** | The one category that is a correctness property rather than a preference. A public UI that fails it excludes people. |
| Cumulative Layout Shift ≤ 0.1 | **error** | Deterministic, under our control, and caused by our own markup. Nothing external moves it. |
| Best practices ≥ 0.9 | **error** | Mostly console errors and insecure requests — all ours. |
| Performance ≥ 0.8 | warn | A score on a shared CI runner moves several points between runs on identical code. An error here trains people to re-run until it passes, which is worse than no gate. |
| LCP ≤ 2.5s | warn | Same variance problem, measured in milliseconds. |
| SEO ≥ 0.9 | warn | Most of this app is behind a login and not meant to be indexed. |

Three audits are switched off outright because they are facts about the
hosting, not about the code: `uses-http2` (Cloudflare decides),
`unused-javascript` (Monaco is loaded from a CDN on demand and Lighthouse
counts it anyway), and `uses-long-cache-ttl` (set in `public/_headers`, which
a static file server does not apply).

## Only one page, and why

`index.html` is the only HTML file the build emits. This is a single-page app:
`/privacy`, `/terms` and every other route are produced by the router at
runtime, not written to disk, so Lighthouse's static server would return 404
for them. An earlier draft of this config listed `privacy.html` and would have
failed in CI for exactly that reason.

Auditing the client-side routes would mean serving the built app with an SPA
rewrite and driving the router — more moving parts than the signal justifies,
because the realistic failure modes on those routes (an unlabelled control, a
missing landmark, a contrast regression) are already covered by the axe tests
in `frontend/src/ui/index.a11y.test.tsx`, which run on every pull request and
do not need a browser to be driven.

What Lighthouse adds on top of those is the page-level picture axe cannot see:
document structure, bundle weight, layout stability, and whether the entry
document itself is sound.

## Measured baseline, 2026-12-10

Three runs on a GitHub runner, against `vite preview` serving the production
bundle. The numbers were consistent across all three.

| Category | Score | Budget |
|---|---|---|
| Performance | 0.99 | warn < 0.95 |
| Accessibility | **1.00** | **error < 1.00** |
| Best practices | 0.96 | error < 0.90 |
| SEO | **1.00** | warn < 0.95 |

| Metric | Measured | Budget |
|---|---|---|
| First Contentful Paint | 524 ms | warn > 1000 ms |
| Largest Contentful Paint | 834 ms | warn > 1500 ms |
| Cumulative Layout Shift | 0.000 | error > 0.02 |
| Total Blocking Time | 0 ms | warn > 150 ms |

### What the first run found

It did not produce a score at all for two attempts — `NO_FCP`, a blank page,
because LHCI's static server does not send a JavaScript content-type and the
module never executed. Once it ran, it scored accessibility 0.90 and SEO 0.86
and found three real defects: two contrast failures on `--accent-soft`, an
unlabelled range input, and a missing `robots.txt`. All three are fixed; both
categories are now 1.00.

### Why accessibility is pinned at 1.00

It is the one category here that is a correctness property rather than a
preference, it currently measures 1.00 on every run, and a single failed audit
drops the category by several points — so a looser budget like 0.98 would not
in practice tolerate anything that 1.00 does not. Pinning it states the intent
plainly: this does not regress.

### Why best-practices is left at 0.90 rather than 0.96

The missing 0.04 is a console CORS error that exists only in the audit
environment: there is no API running beside the preview server, so the config
fetch fails. Pinning the budget to the measured value would be asserting on an
artifact. `errors-in-console` is switched off for the same reason.
