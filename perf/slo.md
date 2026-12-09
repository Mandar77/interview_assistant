# Service level objectives

Written before the load test, because a load test without a stated target only
produces numbers. These are the numbers the test asserts against; if they are
wrong, change them here and the test follows.

Calibrated to what this deployment is: one free-tier Render instance that
sleeps when idle, a free-tier Postgres, and third-party models on free quotas.
Claiming 99.9% here would be a number nobody can staff or pay for.

## Availability

| | Target | Error budget |
|---|---|---|
| API, 30-day window | **99.0%** of requests non-5xx | ~7h 18m |

99.0 and not higher, for a reason worth being explicit about: Render's free
tier **spins the instance down when idle**, and the first request after that
pays a cold start. That is a deliberate cost trade, not a defect, and an
availability target that pretends otherwise would be violated by design.

## Latency

Measured at the edge, excluding cold starts (which are measured separately).

| Class | p95 | p99 | Why |
|---|---|---|---|
| Health probes (`/livez`, `/readyz`) | 150 ms | 400 ms | No I/O beyond a repository handle |
| Config and metadata (`/api/v1/config`) | 400 ms | 1 s | One round trip, no model call |
| Platform reads (assessments, attempts) | 800 ms | 2 s | One Supabase round trip over PostgREST |
| Platform writes | 1.2 s | 3 s | Read-modify-write is two round trips |
| **Cold start, first request** | — | **15 s** | Free-tier spin-up; tracked, not budgeted |

**Model-backed endpoints are excluded from the latency SLO entirely.** Question
generation and evaluation wait on Gemini, whose latency this project does not
control and has already seen vary from 1.3 s to 109 s. Putting them in an SLO
would make the SLO a measurement of Google's week. They are covered by the
timeout budget in `utils/llm_providers/` instead.

## Throughput

Capacity, not aspiration:

- **Sustained: 20 requests/second** on non-model endpoints.
- **Peak: 50 requests/second** for 30 seconds without 5xx.

The practice endpoints are rate limited well below this on purpose, so the
realistic ceiling is the rate limiter rather than the server.

## Recovery

| | Target |
|---|---|
| RPO (data loss) | 24 h — Supabase free-tier daily backup |
| RTO (time to restore) | 4 h — manual, one maintainer |

Honest note: RTO assumes someone is awake. There is no on-call rotation, and
pretending otherwise would not create one.

## What is deliberately not an objective

- **Cold-start latency.** Measured so a regression is visible, not budgeted —
  the fix is a paid instance.
- **Model quality.** Not a reliability property.
- **Frontend Core Web Vitals.** Tracked in `design-audit/`, not here.
