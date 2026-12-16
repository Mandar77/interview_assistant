"""
Telling the ATS what happened.
Location: backend/services/ats_service/outbound.py

The integration was inbound only: a signed webhook created an assignment and
emailed the candidate, and nothing ever went back. A recruiter recorded a
verdict here and then retyped it into their ATS, which is the half of an
integration that makes the other half worth having.

Signing
-------
Identical scheme to the inbound direction, and it calls the same
`expected_signature` rather than reimplementing it:

    X-ATS-Signature: sha256=<hex hmac of "timestamp.body">
    X-ATS-Timestamp: <unix seconds>

Signing "timestamp.body" rather than the body alone is what makes the
receiver able to reject a replay. Sharing one function with the verifier is
the point: two copies of an HMAC scheme drift, and the failure mode is a
receiver that silently accepts nothing.

A separate secret from the inbound one, deliberately. The same key in both
directions means a compromised receiver can forge requests INTO this service,
which is a strictly worse position than having two keys.

Decisions worth stating
-----------------------
**Configured by the operator, not by an org.** The URL is an environment
variable. A per-organisation field in the database would let any employer
admin point this service at ``http://169.254.169.254/`` and read the reply,
which is server-side request forgery with extra steps.

**Not routed through utils/safe_fetch.** That guard refuses non-public
addresses, which is right when a user supplies the URL and wrong here: a
self-hosted deployment's ATS is legitimately on a private network. Whoever
sets this variable already has the environment. The scheme is still checked,
because "https://" with a typo is a mistake rather than a threat model.

**Best effort, and it says so.** Delivery never fails the decision -- the
verdict is recorded and audited before this runs, and losing a webhook must
not lose the hiring decision. There is no retry: retrying properly needs a
queue and a worker, which this tier does not have, so the result is reported
rather than quietly swallowed.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

import httpx

from services.ats_service.signature import expected_signature

logger = logging.getLogger(__name__)

#: One event today. Named rather than implied so a receiver can switch on it
#: when there are more.
EVENT_DECISION = "decision.recorded"

#: An ATS that is slow is not a reason to hold a recruiter's request open.
TIMEOUT_SECONDS = 10.0

ALLOWED_SCHEMES = ("http://", "https://")

#: Why nothing was sent, when nothing was sent.
NOT_CONFIGURED = "not_configured"
NO_SECRET = "no_secret"
BAD_URL = "bad_url"
DELIVERED = "delivered"
REFUSED = "refused"
UNREACHABLE = "unreachable"


def _config() -> tuple[str, str]:
    from config.settings import settings

    return (settings.ats_outbound_url or "").strip(), (
        settings.ats_outbound_secret or ""
    ).strip()


async def send_decision(
    *,
    attempt: Dict[str, Any],
    decision: Dict[str, Any],
    assessment_title: str,
    candidate_email: Optional[str],
    overall_score: Optional[float],
    transport: Any = None,
) -> Dict[str, Any]:
    """POST one hiring decision to the configured ATS. Never raises.

    Returns a record of what happened, which the caller includes in its
    response: a recruiter pressing a button deserves to know whether the
    thing they think just happened actually happened.
    """
    url, secret = _config()
    if not url:
        return {"status": NOT_CONFIGURED}
    if not url.startswith(ALLOWED_SCHEMES):
        logger.error("ATS outbound URL is not http(s); refusing to send")
        return {"status": BAD_URL}
    if not secret:
        # Sending unsigned would be worse than not sending: the receiver has
        # no way to tell this service from anyone who learned the URL.
        logger.error("ATS_OUTBOUND_URL is set but ATS_OUTBOUND_SECRET is not")
        return {"status": NO_SECRET}

    payload = {
        "event": EVENT_DECISION,
        "sent_at": int(time.time()),
        "org_id": decision.get("org_id"),
        "attempt_id": decision.get("attempt_id"),
        "assessment_id": attempt.get("assessment_id"),
        "assessment_title": assessment_title,
        "candidate_username": attempt.get("candidate_username"),
        # The ATS already holds this person; the address is how it matches the
        # record. Omitted rather than guessed when there is no user row.
        "candidate_email": candidate_email,
        "verdict": decision.get("verdict"),
        "decided_at": decision.get("decided_at"),
        "decided_by": decision.get("decided_by_username"),
        "overall_score": overall_score,
    }

    # Signed over the exact bytes sent. Re-serialising on either side would
    # not round-trip key order or separators, and the HMAC would not match.
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    timestamp = str(int(time.time()))

    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=transport
        ) as client:
            response = await client.post(
                url,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-ATS-Signature": expected_signature(secret, timestamp, body),
                    "X-ATS-Timestamp": timestamp,
                },
            )
    except Exception as exc:  # noqa: BLE001
        # The URL and any error text from httpx can name internal hosts, so
        # the type is logged and the caller is told only that it failed.
        logger.exception("ATS outbound delivery failed")
        return {"status": UNREACHABLE, "error": type(exc).__name__}

    if response.status_code >= 400:
        logger.error(
            "ATS outbound rejected", extra={"status": response.status_code}
        )
        return {"status": REFUSED, "code": response.status_code}

    return {"status": DELIVERED, "code": response.status_code}
