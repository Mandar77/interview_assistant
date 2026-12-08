# Security policy

## Reporting a vulnerability

Open a [private security advisory](https://github.com/Mandar77/interview_assistant/security/advisories/new).
Please do not open a public issue for a security problem — that discloses it to
everyone before there is a fix.

A private advisory is used rather than an email address because GitHub provides
it free, it is already authenticated, and it gives us a private place to work on
a patch with you.

## What to expect

This is a personal project with one maintainer, not a funded product. Setting
expectations honestly:

| | |
|---|---|
| First response | within 7 days |
| Assessment | within 14 days |
| Fix for something exploitable | as fast as I can, prioritised over features |
| Bug bounty | none — there is no budget, and saying so is better than implying one |

## Scope

In scope:

- The deployed app: `interview-assistant-8sl.pages.dev` and
  `interview-assistant-api-fabn.onrender.com`
- Anything in this repository

Out of scope:

- Render, Cloudflare, Supabase, Google AI Studio and Groq themselves — report
  those to the provider
- Denial of service by volume. The whole stack is free-tier and trivially
  exhaustible; that is a known property, not a finding. Rate limiting exists to
  stop *accidental* and casual abuse, not a determined attacker.
- Findings from an automated scanner with no demonstrated impact

## Known and accepted

Stated up front so nobody spends time reporting them:

- **Rate limiting is per-instance and in-memory.** It resets on restart and does
  not coordinate across instances. On one free-tier instance that is the right
  trade; see `backend/utils/rate_limit.py`.
- **No MFA.** Password-only, which is why the minimum length is 15 per NIST
  SP 800-63B-4 rather than 8.
- **The access token is held in `localStorage`.** A cookie with `HttpOnly` would
  be better and is a planned change; it is a cross-cutting refactor of the auth
  flow, not a one-line fix.
- **The practice endpoints are unauthenticated by design**, so the anonymous
  mock interview works without signup. They are rate limited.
