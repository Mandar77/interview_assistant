# Production-readiness audit

Measured against *From Class Project to Production Product (Late-2026)*.
Everything proposed here has a **$0, no-credit-card** option, matching the
constraint the rest of the deployment already follows.

> **Status: PARTIAL — paused mid-audit, resume before acting.**
> Sections 1–6 are complete and every finding in them was verified against the
> code, not inferred. Section 7 lists what has not been examined yet.
> Nothing here has been fixed; this document is for approval first.

---

## 0. The one to fix first

### 🔴 Production signs JWTs with a secret published in this repo

`render.yaml:49` sets **`JWT_SECRET_KEY`**. The settings field is `jwt_secret`
([backend/config/settings.py:63](../backend/config/settings.py#L63)), which
pydantic-settings reads from **`JWT_SECRET`**. There is no `validation_alias`
and no `env_prefix`, and `model_config` sets `extra="ignore"` — so the
mismatched name is silently discarded rather than erroring.

The fallback it lands on is a literal in a **public** repository:

```python
jwt_secret: str = Field(default="dev-insecure-secret-change-in-production", ...)
```

Verified locally: with `JWT_SECRET_KEY` exported, `Settings().jwt_secret` still
resolves to that default.

Anyone who reads the repo can mint a token for any `user_id`, `role` and
`org_id`. Combined with a 7-day expiry and no revocation, that is full
impersonation of any employer account.

**Fix (one line, either form):**
- rename the key in `render.yaml` to `JWT_SECRET`, **or**
- `validation_alias=AliasChoices("JWT_SECRET", "JWT_SECRET_KEY")` on the field

Then set a fresh random value and treat every existing session as void.

**Also add a startup guard** — refuse to boot when `APP_ENV=production` and the
secret is still the default. A silent fallback to a published constant is
exactly what hid this; the next misconfiguration should be loud.

---

## 1. Security

| # | Finding | Evidence | Tier | Free fix |
|---|---|---|---|---|
| 1.1 | **No rate limiting anywhere.** 77 routes, zero limiters. The only "429" in the codebase is the Gemini *client* retrying. | grep across all routes | MUST | `slowapi` (Redis-free, in-memory) + Cloudflare free-tier rules |
| 1.2 | **LLM endpoints are unauthenticated *and* unlimited.** `question_service` (7 routes), `evaluation_service` (5), `speech_service` (12), `vision_service` (5) take no auth by design — the anonymous practice flow. With no rate limit, a stranger can exhaust the Gemini/Groq free-tier quota, which is also the DoS path. | route census | MUST | per-IP limit + daily token budget |
| 1.3 | **ATS webhook has no authentication at all.** No HMAC, signature, secret or token. Anyone can POST assignments and trigger invite emails. | `services/ats_service/routes.py` | MUST | HMAC-SHA256 over the raw body + constant-time compare |
| 1.4 | **JWT stored in `localStorage`.** Any XSS exfiltrates it. | [platform.ts:16](../frontend/src/api/platform.ts#L16) | MUST | `HttpOnly; Secure; SameSite=Lax` cookie |
| 1.5 | **7-day access tokens, no revocation.** | `jwt_expire_minutes = 60*24*7` | MUST | 15-min access + rotating refresh |
| 1.6 | **Password minimum is 8 with no MFA.** NIST SP 800-63B-4 requires 15 for password-only. No breached-password blocklist. | [platform_schemas.py:62](../backend/models/platform_schemas.py#L62) | MUST | raise to 15; HIBP k-anonymity API is free |
| 1.7 | **No security headers.** No CSP, HSTS, nosniff, Referrer-Policy or Permissions-Policy. No `_headers` file exists. | `frontend/public/` | MUST | Cloudflare Pages `_headers` — free, one file |
| 1.8 | **Container runs as root**, base image not digest-pinned. | `Dockerfile.hosted:14` — no `USER` | MUST | add a non-root user; pin `python:3.11-slim@sha256:…` |
| 1.9 | **Possible IDOR in attempt ownership.** `candidate_user_id not in (user.id, None)` — the `None` means an attempt whose owner is unset passes for *any* candidate. | `proctoring_service/routes.py` `_owned_attempt` | MUST | drop `None` from the tuple; deny when owner is unset |
| 1.10 | CI actions pinned by **tag, not SHA**; no SBOM, signing, provenance or SAST. | `.github/workflows/` | SHOULD | pin SHAs; add Trivy + Semgrep + `attest-build-provenance` (all free on public repos) |

### Already correct — do not redo

- Platform routes are properly guarded and **scope queries by `org_id`**
  (`where={"org_id": user.org_id}`), with `_owned_assessment` / `_owned_attempt`
  helpers for object-level checks. assessment 11/12, proctoring 5/6, comms 4/5,
  culture 3/4, scheduler 3/4 — every exception is `/health` or signup/login.
- `gitleaks` runs in CI; secret scan is green.
- CORS uses an explicit origin allow-list, never `*` with credentials.
- Pydantic validates request bodies; bcrypt (72-byte truncation handled).
- TLS 1.3 + automated certs come free from Render and Cloudflare.

---

## 2. Data and recoverability

| # | Finding | Tier | Free fix |
|---|---|---|---|
| 2.1 | **No backups, and the data is ephemeral.** `db/sql_repository.py` was never written, so `STORAGE_BACKEND=sql` silently falls back to JSON files on Render's ephemeral disk. Every redeploy loses all platform data. | MUST | write `SqlRepository` against Supabase Postgres (free, no card); its PITR covers the backup requirement |
| 2.2 | No restore drill — nothing to restore. | MUST | after 2.1: monthly scripted restore to a scratch DB |
| 2.3 | No account deletion or data export endpoint. | MUST (GDPR) | two endpoints on the existing repository interface |
| 2.4 | No migration tooling. | SHOULD | Alembic, once 2.1 lands |

The guide's GitLab example is this exact failure: *"out of 5 backup/replication
techniques deployed none are working reliably."* Here it is worse — there are
zero, and the loss is routine rather than accidental.

---

## 3. Observability

| # | Finding | Tier | Free fix |
|---|---|---|---|
| 3.1 | Logs are unstructured (`logging.basicConfig`), no JSON, no redaction. | MUST | `python-json-logger`; redact at the formatter |
| 3.2 | **No request or trace IDs** — a failure cannot be followed across services. | MUST | middleware generating/propagating `X-Request-ID` |
| 3.3 | **No error tracking.** Sentry/Rollbar absent from both backend and frontend. | MUST | Sentry free tier: 5k errors/month |
| 3.4 | **No uptime monitoring.** Nothing notices an outage. | MUST | UptimeRobot / Better Stack free tier |
| 3.5 | Only `/health`. No `/readyz` vs `/livez` split, so a liveness probe would restart on a *dependency* failure. | SHOULD | split them; readiness checks the repo, liveness never checks dependencies |
| 3.6 | No SLOs, no error budget, no alerting. | SHOULD | one SLO (99.5% / p95 < 1s) + a burn-rate alert |

`lifespan` exists, so graceful shutdown has a hook to build on.

---

## 4. Testing

Backend is well covered for a project this size: 16 suites, `test_platform_e2e`
49/49 and `test_providers` 59/59 gating every PR, plus nightly integration runs.

| # | Gap | Tier |
|---|---|---|
| 4.1 | **Zero frontend tests** — no unit, component or E2E. No Playwright/Cypress. The entire UI is untested in CI. | MUST |
| 4.2 | No accessibility testing despite a public UI. | MUST (`axe-core`, free) |
| 4.3 | No authorization regression tests proving user A cannot read user B's records — the one class of test that would have caught 1.9. | MUST |
| 4.4 | No load test against stated SLOs. | SHOULD (k6 free) |

---

## 5. Compliance and product

| # | Gap | Tier |
|---|---|---|
| 5.1 | No privacy policy, terms of service, or cookie notice — while processing audio, video and biometric-adjacent body-language data. | MUST |
| 5.2 | No data retention or deletion policy for recordings and screenshots. | MUST |
| 5.3 | WCAG 2.2 AA not audited. Contrast and radii are verified; keyboard traversal, focus order and target size are not. | MUST |
| 5.4 | No `security.txt`, no incident-response plan. | SHOULD |

The data classes here are sensitive — webcam, microphone, screen capture. That
raises 5.1 and 5.2 above their usual priority.

---

## 6. Cost

Free tier throughout, and Render/Cloudflare/Gemini/Groq have no card on file,
so the exposure is **quota exhaustion, not a bill**. Finding 1.2 is the live
risk: unauthenticated, unlimited LLM endpoints. Per-user token quotas and a
daily cap are the mitigation (guide's LLM10, Unbounded Consumption).

---

## 7. Not yet examined

Resume here:

- Input-validation depth (SSRF on the culture crawler; upload validation in `speech_service`)
- Prompt-injection surface — the JD is attacker-controlled text fed to an LLM (OWASP LLM01)
- WebSocket authentication and origin checking
- Frontend dependency/bundle budget, Core Web Vitals, Lighthouse
- Email deliverability (SPF/DKIM/DMARC) if invites are sent for real
- Idempotency keys on side-effecting POSTs

---

## Suggested order

1. **§0 JWT secret** — minutes, and nothing else matters while it stands
2. **1.3 webhook auth, 1.9 IDOR, 1.1/1.2 rate limiting** — all cheap, all exploitable today
3. **1.7 headers, 1.8 non-root container** — one file and three lines
4. **2.1 Supabase persistence** — the largest piece; also closes 2.2 and 2.3
5. **3.3/3.4 Sentry + uptime** — an afternoon, and you stop finding out from users
6. **4.1/4.3 frontend and authz tests**
7. **5.1/5.2 legal pages and retention**
