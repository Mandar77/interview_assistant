"""
Webhook signature verification.
Location: backend/services/ats_service/signature.py

The ATS webhook used to accept any request. Its docstring justified that as
being "like a real provider webhook", which has it backwards: real providers
sign. Stripe, GitHub, Greenhouse, Workday and every other serious sender gives
you a shared secret and an HMAC header precisely because a public URL that
performs writes cannot trust its caller.

What the unauthenticated version allowed: anyone could create assignments
against a published assessment and make this service send an invite email to
any address they chose. That is an open spam relay wearing your domain's
reputation, not merely an integrity problem.

Scheme (GitHub's, because it is the one people recognise):

    X-ATS-Signature: sha256=<hex hmac of the raw body>
    X-ATS-Timestamp: <unix seconds>

The HMAC covers ``timestamp.body`` rather than the body alone, so a captured
request cannot be replayed once the window closes -- signing only the body
leaves a valid signature valid forever.

Three details that matter and are easy to get wrong:

* **Raw bytes, not re-serialised JSON.** ``json.dumps(await request.json())``
  will not round-trip whitespace or key order, so the HMAC would not match.
* **Constant-time comparison.** ``==`` on a hex digest leaks, through timing,
  how many leading characters were right, which is enough to forge one byte at
  a time.
* **Unset secret is fatal in production.** Same rule as the JWT secret: a
  security control that silently turns itself off is worse than no control,
  because it reads as protection.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time

from fastapi import HTTPException, Request

from config.settings import settings

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "x-ats-signature"
TIMESTAMP_HEADER = "x-ats-timestamp"

# How far out of date a signed request may be. Long enough to tolerate clock
# skew and a slow network, short enough that a captured request is useless by
# the time it is replayed.
MAX_SKEW_SECONDS = 300


def _is_production() -> bool:
    return settings.app_env.lower() in ("production", "prod")


def expected_signature(secret: str, timestamp: str, body: bytes) -> str:
    """The value the sender should put in the signature header."""
    mac = hmac.new(secret.encode("utf-8"), digestmod=hashlib.sha256)
    mac.update(timestamp.encode("utf-8"))
    mac.update(b".")
    mac.update(body)
    return "sha256=" + mac.hexdigest()


async def verify_webhook_signature(request: Request) -> None:
    """FastAPI dependency. Raises 401/403 unless the request is authentic."""
    secret = (settings.ats_webhook_secret or "").strip()

    if not secret:
        if _is_production():
            # Fail closed. An unsigned webhook in production is an open relay.
            logger.error("ATS_WEBHOOK_SECRET is unset in production; rejecting webhook")
            raise HTTPException(
                status_code=503,
                detail="Webhook receiver is not configured.",
            )
        logger.warning(
            "ATS_WEBHOOK_SECRET is unset; accepting unsigned webhook. "
            "This is permitted outside production only."
        )
        return

    signature = request.headers.get(SIGNATURE_HEADER, "")
    timestamp = request.headers.get(TIMESTAMP_HEADER, "")
    if not signature or not timestamp:
        raise HTTPException(
            status_code=401,
            detail=f"Missing {SIGNATURE_HEADER} or {TIMESTAMP_HEADER}.",
        )

    try:
        sent_at = int(timestamp)
    except ValueError:
        raise HTTPException(status_code=401, detail="Malformed timestamp.")

    skew = abs(time.time() - sent_at)
    if skew > MAX_SKEW_SECONDS:
        raise HTTPException(
            status_code=401,
            detail=f"Timestamp outside the {MAX_SKEW_SECONDS}s window.",
        )

    # The raw bytes, exactly as sent. Starlette caches this, so reading it here
    # does not stop the route from parsing the same body afterwards.
    body = await request.body()

    if not hmac.compare_digest(expected_signature(secret, timestamp, body), signature):
        logger.warning("ATS webhook signature mismatch from %s", request.client)
        raise HTTPException(status_code=403, detail="Invalid signature.")
