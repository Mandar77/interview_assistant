"""
Rate limiting.
Location: backend/utils/rate_limit.py

The app had none. 77 routes, no limiter anywhere -- the only 429 in the
codebase was the Gemini client retrying *someone else's* limit.

That matters most for the practice flow. Question generation, evaluation,
transcription and vision are deliberately unauthenticated so the anonymous mock
interview works without signup, and they each cost a call to a metered upstream
(Gemini, Groq). Unauthenticated plus unmetered means one script can exhaust the
free-tier quota for everybody, which is a denial of service that costs the
attacker nothing. OWASP calls this API4 Unrestricted Resource Consumption, and
LLM10 Unbounded Consumption.

Implemented as middleware rather than per-route decorators: with 77 routes, a
decorator per route is 77 chances to forget one, and the ones most worth
protecting are exactly the ones nobody remembers to annotate. Path prefixes
mean a new route under an existing prefix is covered the day it is written.

**Known limits, stated plainly.** State is in-process, so it resets on restart
and is per-instance. On Render's free tier that is one instance and a restart
is already disruptive, so this is the right trade for now. It stops scripted
abuse and accidental loops; it is not a defence against a distributed attacker.
That job belongs to Cloudflare in front of the origin. Moving to shared state
means swapping `_Bucket` for Redis and nothing else.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)


@dataclass
class Rule:
    """A token bucket: `capacity` requests, refilled over `per_seconds`.

    `name` is half the bucket key, so two rules sharing a name share a bucket.
    That is a feature when the rules are identical and a bug when they are
    not: login and signup were both called "auth" with different capacities
    and refill rates, so one login request converted a five-minute wait into
    a full signup budget -- five times the intended rate -- and a user
    mistyping their password spent their signup allowance. Give every rule
    with its own numbers its own name.
    """

    name: str
    capacity: int
    per_seconds: float
    #: Shown to whoever is refused. The default talks about model quota, which
    #: is true of the generation endpoints and nonsense on /auth/login.
    reason: str = (
        "This endpoint is rate limited to keep the free-tier model quota "
        "available for everyone."
    )

    @property
    def refill_per_second(self) -> float:
        return self.capacity / self.per_seconds


# Ordered: the first matching prefix wins, so put the strict ones first.
RULES: Tuple[Tuple[str, Rule], ...] = (
    # Joining an organisation from an invite. Deliberately the loosest of the
    # three credential rules, because it is the only one an attacker cannot
    # drive: it needs a 256-bit token that an authenticated admin created and
    # that is bound to one address, single use, and expiring. Onboarding a
    # team of fifteen from one office IP is ordinary; five per fifteen minutes
    # made it an afternoon.
    #
    # Must precede the /auth/login and /auth/signup prefixes? No -- it shares
    # none of their text. Listed first only to keep the credential rules
    # together, strictest last.
    ("/api/v1/auth/join", Rule(
        "join", capacity=30, per_seconds=300,
        reason=(
            "Too many join attempts from this address. Wait a moment and use "
            "your invite link again."
        ),
    )),
    # Credential endpoints. Tight enough to make online guessing useless,
    # loose enough to survive a user mistyping their password a few times.
    #
    # Separate names: see the Rule docstring. These two had the same one.
    ("/api/v1/auth/login", Rule(
        "login", capacity=8, per_seconds=300,
        reason="Too many sign-in attempts. Wait a moment and try again.",
    )),
    ("/api/v1/auth/signup", Rule(
        "signup", capacity=5, per_seconds=900,
        reason=(
            "Too many accounts created from this address. If a colleague "
            "invited you, use their invite link instead."
        ),
    )),
    # Metered upstreams. A real interview makes a handful of these per minute;
    # anything past that is a loop or a scraper.
    ("/api/v1/questions", Rule("llm", capacity=12, per_seconds=300)),
    ("/api/v1/evaluation", Rule("llm", capacity=20, per_seconds=300)),
    ("/api/v1/feedback", Rule("llm", capacity=20, per_seconds=300)),
    ("/api/v1/vision", Rule("llm", capacity=20, per_seconds=300)),
    ("/api/v1/speech", Rule("stt", capacity=60, per_seconds=300)),
    ("/api/v1/code-execution", Rule("exec", capacity=30, per_seconds=300)),
    # Everything else, including the platform CRUD, which is authenticated and
    # cheap. Generous: this is a backstop, not a throttle.
    ("/api/", Rule("default", capacity=300, per_seconds=60)),
)

# Paths that must never be limited: a limiter that 429s the health check
# teaches the platform to restart a healthy instance.
#
# These all sit outside /api/, so `_rule_for` already returns None for them
# and the list is belt-and-braces. The suffix below is not: every service
# publishes its own `/api/v1/<service>/health`, those DO match the default
# rule, and `healthCheckPath` in render.yaml points at one of them
# (/api/v1/evaluation/health). The comment above described an intention this
# list did not cover for the one probe that actually runs.
EXEMPT_PREFIXES: Tuple[str, ...] = ("/health", "/livez", "/readyz", "/docs", "/openapi.json", "/redoc")

#: Every service's own health route, wherever it is mounted. Safe to exempt
#: wholesale: a health endpoint is by definition cheap and calls nothing
#: metered, so there is nothing behind one worth rationing.
EXEMPT_SUFFIXES: Tuple[str, ...] = ("/health", "/livez", "/readyz")


@dataclass
class _Bucket:
    tokens: float
    last: float


class _Limiter:
    """In-process token buckets keyed by (client, rule)."""

    def __init__(self) -> None:
        self._buckets: Dict[Tuple[str, str], _Bucket] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    def _sweep(self, now: float) -> None:
        """Drop buckets that have been full for a while.

        Without this the dict grows one entry per distinct IP for the lifetime
        of the process -- a slow memory leak that a scanner turns into a fast
        one.
        """
        if now - self._last_sweep < 300:
            return
        self._last_sweep = now
        stale = [k for k, b in self._buckets.items() if now - b.last > 3600]
        for k in stale:
            self._buckets.pop(k, None)
        if stale:
            logger.debug("rate_limit: swept %d idle buckets", len(stale))

    def check(self, client: str, rule: Rule) -> Tuple[bool, float]:
        """Consume one token. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        key = (client, rule.name)
        with self._lock:
            self._sweep(now)
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=float(rule.capacity), last=now)
                self._buckets[key] = bucket

            elapsed = now - bucket.last
            bucket.last = now
            bucket.tokens = min(
                float(rule.capacity), bucket.tokens + elapsed * rule.refill_per_second
            )

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0.0

            deficit = 1.0 - bucket.tokens
            return False, max(1.0, deficit / rule.refill_per_second)


_limiter = _Limiter()


def _limits_enabled() -> bool:
    """Whether to enforce limits at all.

    Added because the limiter broke things it was never meant to touch. The
    nightly end-to-end suite generates several interviews in a few minutes and
    started failing with KeyError: 'questions' -- a 429 body has no questions
    in it -- and the load test recorded a 59% failure rate on /api/v1/config,
    which was it measuring this module rather than the server.

    Both are legitimate traffic that happens to look like abuse. A limit with
    no way to turn it off for a known-good caller is a limit that gets removed
    entirely the first time it is inconvenient.

    Disabling is refused in production, where the limiter is the only thing
    standing between an unauthenticated endpoint and a metered upstream.
    """
    if os.environ.get("RATE_LIMIT_ENABLED", "true").lower() not in ("false", "0", "no"):
        return True
    if os.environ.get("APP_ENV", "").lower() in ("production", "prod"):
        logger.error(
            "RATE_LIMIT_ENABLED=false ignored in production: the practice "
            "endpoints are unauthenticated and call a metered upstream."
        )
        return True
    logger.warning("rate limiting is DISABLED (RATE_LIMIT_ENABLED=false)")
    return False


def _client_key(request: Request) -> str:
    """Identify the caller.

    Behind Render and Cloudflare the socket peer is a proxy, so the real client
    is in a forwarded header. Only the leftmost X-Forwarded-For entry is used
    and only because this process is never exposed directly -- if it ever is,
    the header is attacker-controlled and this must change.
    """
    cf = request.headers.get("cf-connecting-ip")
    if cf:
        return cf.strip()
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _rule_for(path: str) -> Optional[Rule]:
    for prefix, rule in RULES:
        if path.startswith(prefix):
            return rule
    return None


def is_exempt(path: str) -> bool:
    """Whether this path is never rate limited."""
    return path.startswith(EXEMPT_PREFIXES) or path.endswith(EXEMPT_SUFFIXES)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, exempt: Iterable[str] = EXEMPT_PREFIXES) -> None:
        super().__init__(app)
        self._exempt = tuple(exempt)

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if request.method == "OPTIONS" or path.startswith(self._exempt) or path.endswith(
            EXEMPT_SUFFIXES
        ):
            return await call_next(request)

        rule = _rule_for(path)
        if rule is None or not _limits_enabled():
            return await call_next(request)

        client = _client_key(request)
        allowed, retry_after = _limiter.check(client, rule)
        if allowed:
            return await call_next(request)

        logger.warning("rate_limit: %s exhausted '%s' on %s", client, rule.name, path)
        return JSONResponse(
            status_code=429,
            content={
                "detail": f"Too many requests. {rule.reason}",
                "retry_after_seconds": int(retry_after),
            },
            # RFC 9110: tell the client when to come back instead of making it guess.
            headers={"Retry-After": str(int(retry_after))},
        )
