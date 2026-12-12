"""
Closing attempts nobody came back to.
Location: backend/services/proctoring_service/expiry.py

Expiry is evaluated lazily, when a candidate submits. That covers the person
who runs over and presses the button anyway. It does not cover the person who
closes the laptop and never returns: their attempt sits at status "started"
for ever, their autosaved work is never scored, and the recruiter's panel
shows an assessment still in progress weeks after the window shut.

Why an endpoint and not a background task
-----------------------------------------
This tier has no scheduler, and a background loop would be worse than none.
The hosted container is frozen between requests -- measured at 1.1 seconds of
monotonic time per 15 seconds of wall clock -- so an asyncio timer set for
five minutes fires an hour late, or not at all. A sweep that runs at
unpredictable intervals and silently finalises people's work is not something
to deploy.

So it is a request, and the caller is the external cron that render.yaml
already describes for keeping the instance warm. One job, two purposes.

Two things it must not do
-------------------------
**Run unauthenticated.** It mutates candidate records and triggers scoring.
With no secret configured it refuses entirely rather than running openly --
failing closed, because the failure mode of the alternative is "anyone on the
internet can close every live attempt".

**Finalise the whole backlog in one call.** Each finalisation runs the
scorer, which for AI-scored questions is a model call, on a box with a tenth
of a CPU. An unbounded sweep would either time out or exhaust the model quota
for everyone else. It takes a bounded batch and reports how many remain, so
the next tick picks up where this one stopped.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from services.proctoring_service.timing import is_past_grace

logger = logging.getLogger(__name__)

#: Most attempts closed per call. Small on purpose: each one runs the scorer.
#: A backlog drains over several ticks rather than in one request that times
#: out halfway and leaves half the batch in an unknown state.
DEFAULT_BATCH = 5
MAX_BATCH = 25


def count_expired(attempts: List[Dict[str, Any]]) -> int:
    """How many attempts are due, ignoring the batch cap.

    Separate from find_expired because that one clamps to MAX_BATCH, which
    is right for a batch and wrong for a count: reporting "25 remaining"
    when there are two hundred would tell the operator the backlog is
    draining when it is not.
    """
    return sum(
        1
        for a in attempts
        if isinstance(a, dict)
        and a.get("status") == "started"
        and a.get("deadline")
        and is_past_grace(a.get("deadline"))
    )


def find_expired(attempts: List[Dict[str, Any]], limit: int = DEFAULT_BATCH) -> List[Dict[str, Any]]:
    """Attempts that are still open and whose window has closed.

    Ordered oldest deadline first, so a backlog drains in the order the
    windows actually shut rather than in whatever order the store returns.
    An attempt with no deadline is never swept: `is_past_grace` fails open
    for an unreadable one, and sweeping those would close attempts whose
    window we cannot actually prove has ended.
    """
    limit = max(1, min(int(limit or DEFAULT_BATCH), MAX_BATCH))
    due = [
        a
        for a in attempts
        if isinstance(a, dict)
        and a.get("status") == "started"
        and a.get("deadline")
        and is_past_grace(a.get("deadline"))
    ]
    due.sort(key=lambda a: a.get("deadline") or "")
    return due[:limit]
