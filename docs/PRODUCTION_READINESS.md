# Production-readiness audit

Measured against *From Class Project to Production Product (Late-2026)*.
Everything here has a **$0, no-credit-card** option, matching the constraint the
rest of the deployment follows.

**Status: audited, and the MUSTs are implemented.** What remains needs an
account or a decision only the maintainer can make — those are listed at the
end, not hidden in the table.

---

## 0. The critical one — FIXED

### Production signed JWTs with a secret published in this repo

`render.yaml` set `JWT_SECRET_KEY`. The settings field is `jwt_secret`, which
pydantic-settings reads from `JWT_SECRET`, and `extra="ignore"` discarded the
mismatch silently. Every production token was signed with the field's default,
`"dev-insecure-secret-change-in-production"` — a literal in a **public** repo.
Anyone reading it could mint a token for any user, role and org.

Verified rather than assumed: exporting `JWT_SECRET_KEY` left
`Settings().jwt_secret` on the default.

Fixed three ways, because one was not enough:

- `AliasChoices("JWT_SECRET", "JWT_SECRET_KEY")` so neither spelling falls through
- `render.yaml` deliberately **keeps** `JWT_SECRET_KEY` — renaming a `sync:false`
  key declares a new empty variable and orphans the value already set, turning a
  config fix into an outage
- `get_settings()` refuses to return in production when the secret is still the
  default, under 32 characters, or `DEBUG` is on

> **Requires you:** set a real value. See the checklist.

---

## 1. Security

| # | Finding | Status |
|---|---|---|
| 1.1 | No rate limiting across 77 routes | **Fixed** — per-path middleware, not 77 decorators. Registered inside CORS so a 429 still carries `Access-Control-Allow-Origin`. Probes exempt. |
| 1.2 | LLM endpoints unauthenticated *and* unmetered | **Fixed** — covered by 1.1. They stay unauthenticated by design so the anonymous demo works. |
| 1.3 | ATS webhook completely unauthenticated, and it sends email | **Fixed** — HMAC-SHA256 over `timestamp.body`, constant-time compare, 300s replay window, fail-closed in production. |
| 1.4 | JWT in `localStorage` | **Open** — documented in `SECURITY.md`. A cookie refactor touches the whole auth flow; doing it badly is worse than the current state. |
| 1.5 | 7-day non-revocable tokens | **Fixed** — 60 minutes. |
| 1.6 | Password minimum 8, no breach check | **Fixed** — 15 per NIST SP 800-63B-4 (8 requires a second factor; there is none), 72-byte cap because bcrypt silently truncates there, HIBP via k-anonymity. |
| 1.7 | No security headers | **Fixed** — CSP, HSTS, nosniff, Referrer-Policy, Permissions-Policy, COOP/CORP via Cloudflare `_headers`. Tested by replaying the real file over `dist/`. |
| 1.8 | Container ran as root | **Fixed** — uid 10001, code tree read-only, asserted in CI by `id -u`. |
| 1.9 | IDOR: `None` matched every candidate | **Fixed** — proved it: old code 200, fix 403. |
| 1.10 | Actions on floating tags, no SBOM/SAST | **Fixed** — all 13 pinned by SHA; Trivy scans the image. SAST remains open. |

## 2. Data and recoverability

| # | Finding | Status |
|---|---|---|
| 2.1 | **No persistence** — `sql_repository.py` never existed, so data died on every redeploy | **Fixed** — PostgREST over httpx, one `jsonb` table, `schema.sql` with RLS enabled and no policy. Silent fallback to JSON is now **fatal** in production. |
| 2.2 | No restore drill | **Open** — Supabase PITR covers the backup; the drill is a calendar item. |
| 2.3 | No account deletion or export | **Fixed** — `GET /me/export`, `DELETE /me`. Employers refused with a reason; assignments anonymised so funnel counts stay honest. |
| 2.4 | No migrations | **N/A** — a document store with one table has nothing to migrate. |

## 3. Observability

| # | Finding | Status |
|---|---|---|
| 3.1 | Unstructured logs, no redaction | **Fixed** — JSON lines in production, redaction for tokens/keys/passwords. |
| 3.2 | No request ids | **Fixed** — `ContextVar` (not thread-local: one event-loop thread serves many requests), echoed as `X-Request-ID`. |
| 3.3 | No error tracking | **Open** — needs a Sentry account. Structured logs plus request ids cover most of the need meanwhile. |
| 3.4 | No uptime monitoring | **Open** — needs an account; `/livez` is ready to point at. |
| 3.5 | Only `/health` | **Fixed** — `/livez` checks nothing on purpose; `/readyz` drains without killing. |
| 3.6 | No SLOs | **Open** — a decision, not code. |

## 4. Testing

| # | Finding | Status |
|---|---|---|
| 4.1 | Zero frontend tests | **Fixed** — Vitest + jsdom, 28 tests. |
| 4.2 | No accessibility testing | **Fixed** — axe over the primitives. Found a real bug immediately: `Label` was typed `HTMLAttributes`, which omits `htmlFor`. |
| 4.3 | No authorization regression tests | **Fixed** — 12 assertions, in CI. |
| 4.4 | No load test | **Open** — k6 is free; needs a target and a stated SLO first. |

## 5. Compliance

| # | Finding | Status |
|---|---|---|
| 5.1 | No privacy policy or terms | **Fixed** — `/privacy`, `/terms`, written from what the code does. |
| 5.2 | No retention statement | **Fixed** — stated in the privacy notice: audio, camera frames and screen captures are not stored; derived scores are. |
| 5.3 | WCAG not audited | **Partial** — contrast measured in a browser, keyboard and labelling covered by axe. A full audit is open. |
| 5.4 | No `security.txt`, no policy | **Fixed** — RFC 9116 plus `SECURITY.md`, which states known-and-accepted items so nobody wastes time reporting them. |

## 6. Cost

Free tier throughout and no card on file, so the exposure is quota exhaustion
rather than a bill — addressed by 1.1/1.2.

---

## 7. Previously not examined — now done

Every surface this section once listed as unreviewed has been looked at, and
four of the six held real vulnerabilities.

| Surface | Outcome |
|---|---|
| **SSRF** on the culture crawler | **Real.** A *readable* SSRF — unvalidated URL, response returned to the caller. Fixed with resolved-IP checks and per-redirect-hop revalidation. 21 tests. |
| **Upload validation** in `speech_service` | **Real.** `await audio.read()` with no cap — an OOM kill on a 512 MB instance. Now capped while reading; format from magic bytes, not filename. |
| **Prompt injection** (LLM01) | **Real.** The answer was interpolated raw above the scoring keys — a candidate could grade themselves. Nonce-fenced. Reduces, does not eliminate. 17 tests. |
| **WebSocket** auth and origin | **Real.** No origin check, no cap, and a duplicate session id silently clobbered a live one. WebSockets never reach the HTTP rate limiter. 17 tests. |
| **Lighthouse / Core Web Vitals** | Budgets added to the nightly run. Thresholds not yet calibrated against a real run — see `perf/lighthouse.md`. |
| **Email deliverability** (SPF/DKIM/DMARC) | **Still open.** Needs a domain, which this deployment does not have. |

Two more found along the way, neither of which was on the original list:

- **Arbitrary file write** via `session_id` in three places. `pathlib`'s `/`
  *discards the base* when the right side is absolute, so stripping `..` is
  not enough. 20 tests.
- **A ReDoS in the prompt-injection fix itself**, caught by CodeQL on its
  first run. Quadratic on attacker-controlled input.

## 8. Still open

| Item | Why it is still open |
|---|---|
| JWT in `localStorage` | **Examined and deliberately not changed.** The frontend (`*.pages.dev`) and API (`*.onrender.com`) sit under different public suffixes, so they are cross-site. A cookie would need `SameSite=None`, which re-admits CSRF and requires token machinery the app does not have — trading an XSS risk the CSP already blocks for a CSRF risk it does not. Revisit if both ever move under one domain. |
| Token revocation | **Closed.** Logout was client-only; a "signed out" token stayed valid for its full hour. Now stamps `tokens_valid_after` on the user record, which is already loaded to authenticate every request — so revocation costs no extra query, no denylist and no cleanup job. |
| Restore drill | Supabase PITR covers the backup; the drill is a calendar item, not code. |
| SPF/DKIM/DMARC | Needs a domain. |
| 63 CodeQL alerts | Triaged in [CODEQL_TRIAGE.md](CODEQL_TRIAGE.md). False positives from sanitisers CodeQL does not model — `safe_path_in`, `redact`, `assert_safe_url`. Closing them properly needs custom sanitiser models, not code changes. The `stack-trace-exposure` findings that were owed a trace have been traced: two were real and are fixed, the one remaining is the deliberate `/readyz` allow-list. |

## 9. Done, for the record

Closed since this document was written, with the measurement that proved it:

| | |
|---|---|
| Lighthouse budgets | Calibrated against three consistent runs. Accessibility and SEO are **1.00** — they were 0.90 and 0.86 before the audit found two contrast failures, an unlabelled slider and a missing `robots.txt`. |
| Load-test thresholds | Calibrated. They had been copied from the production SLO and left two orders of magnitude of slack against a measured 1.09 ms p95. |
| Token revocation | Logout now invalidates server-side. Verified against production. |
| Rate limiting | Was breaking the test suites and the load test. Now disableable outside production. |

The contrast correction is worth singling out: **this project's own audit reported zero failures and was wrong**, because it measured text against the nearest opaque ancestor rather than compositing the translucent layer actually behind it. Recorded in [design-audit/QA.md](../design-audit/QA.md).
