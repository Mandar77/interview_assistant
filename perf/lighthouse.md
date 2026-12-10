# Lighthouse budgets

Why these thresholds, and why some are `warn` rather than `error`.

> **The numbers have not been calibrated against a real run.** Lighthouse
> could not be executed on the machine these were written on, so they are
> reasoned starting points, not measurements. The first nightly run is what
> will say whether they are right.
>
> If a threshold turns out to be wrong, the fix is to change the number in
> `.lighthouserc.json` and say why here -- not to delete the assertion. A
> budget that was loosened once with a reason is still a budget; one that
> was deleted is not.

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
