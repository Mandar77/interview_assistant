"""
Server-authoritative attempt timing.
Location: backend/services/proctoring_service/timing.py

An attempt used to have no deadline at all. `AssessmentAttempt` carried
`started_at` and nothing else, nothing read it, and `POST /attempts/start`
minted a fresh attempt on every call -- so a "45-minute assessment" could be
taken over three days, and a page refresh handed out a new clock. The timer in
the candidate's browser was the only one, which means there was no timer: it
lives in React state, it stops when the tab closes, and anyone with devtools
can set it to whatever they like.

Everything here is deliberately pure and stringly-typed at the edges, because
the repository stores ISO-8601 strings in jsonb and the rest of the service
already speaks that dialect. Keeping the arithmetic in one module is the point
-- a deadline computed in three places is a deadline that disagrees with
itself.

A note on the grace period. It exists for the request that left the browser
half a second before the deadline and arrived half a second after it: network
latency should not cost a candidate their last answer. It is not an extension,
which is what `extra_time_pct` is for.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

# How late a submission may arrive and still count. Covers request latency and
# small clock differences, not a slow finisher.
SUBMIT_GRACE_SECONDS = 10

# The largest accommodation that can be granted. An uncapped multiplier read
# from stored data is an unbounded deadline one bad write away.
MAX_EXTRA_TIME_PCT = 2.0


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    """Serialise for storage and for the wire, always UTC, always suffixed.

    `isoformat()` on an aware datetime yields "+00:00"; JavaScript's Date
    parses that correctly, but so much tooling expects "Z" that normalising
    here avoids a class of off-by-one-timezone bug downstream.
    """
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    """Read a stored timestamp back, tolerating what we and others write.

    Returns None rather than raising on anything unparseable. A corrupt or
    missing deadline must not 500 a candidate out of an attempt they are in
    the middle of; the callers below treat None as "no deadline known", which
    fails open. Failing closed here would mean one bad row locks someone out
    of an assessment, which is the worse of the two.
    """
    if not value:
        return None
    try:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    # A naive timestamp from older data is assumed UTC, which is what the
    # service has always written.
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def clamp_extra_time(pct: Optional[float]) -> float:
    """Normalise an accommodation into a sane, bounded multiplier."""
    try:
        value = float(pct or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if value != value:  # NaN: every comparison below would be False
        return 0.0
    return max(0.0, min(value, MAX_EXTRA_TIME_PCT))


def compute_deadline(
    started_at: datetime, duration_min: int, extra_time_pct: float = 0.0
) -> datetime:
    """When this attempt closes.

    The duration floor of one minute matches Assessment.total_duration_min:
    an assessment with no questions must still yield a deadline in the future,
    or starting it would immediately expire it.
    """
    minutes = max(1, int(duration_min)) * (1.0 + clamp_extra_time(extra_time_pct))
    return started_at + timedelta(minutes=minutes)


def seconds_remaining(deadline: Optional[str], now: Optional[datetime] = None) -> Optional[int]:
    """Whole seconds left, floored at zero. None when there is no deadline."""
    end = parse_iso(deadline)
    if end is None:
        return None
    delta = (end - (now or utc_now())).total_seconds()
    return max(0, int(delta))


def is_expired(deadline: Optional[str], now: Optional[datetime] = None) -> bool:
    """Has the window closed? No deadline means no expiry (fails open)."""
    end = parse_iso(deadline)
    if end is None:
        return False
    return (now or utc_now()) > end


def is_past_grace(deadline: Optional[str], now: Optional[datetime] = None) -> bool:
    """Is this too late to accept even allowing for network latency?"""
    end = parse_iso(deadline)
    if end is None:
        return False
    return (now or utc_now()) > end + timedelta(seconds=SUBMIT_GRACE_SECONDS)
