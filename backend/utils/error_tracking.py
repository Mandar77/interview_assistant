"""
Error tracking.
Location: backend/utils/error_tracking.py

Optional by design: with no `SENTRY_DSN` set, nothing is imported, nothing is
sent, and the app behaves exactly as it did before. The same pattern as the
Cloudflare deploy job -- a capability that needs someone else's account should
degrade to absent, not to broken.

Structured logs already carry a request id, so an error can be traced through
Render's log search without this. What Sentry adds is aggregation (a thousand
occurrences of one bug collapse into one issue with a count), a stack trace
with local variables, and a notification instead of a search.

**What is deliberately NOT sent, and why it needs saying.** sentry-sdk 3.0
removed `send_default_pii` in favour of `data_collection`, and its migration
guide is explicit that the new defaults collect *more* than
`send_default_pii=False` did: user identity, HTTP request and response bodies,
file paths, and -- the one that matters most here -- generative AI inputs and
outputs.

For this app, `gen_ai` inputs and outputs are the job description someone
pasted and the answer they gave in an interview. Leaving the 3.x defaults
alone would ship interview transcripts to a third party as a side effect of
turning on error reporting. The explicit `data_collection` block below is
therefore not boilerplate; it is the point.

The `before_send` hook additionally runs the same redaction the logger uses,
because an exception message built by string-formatting a URL or a header is
the usual way a credential escapes.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_initialised = False


def _scrub(event: Dict[str, Any], _hint: Any) -> Optional[Dict[str, Any]]:
    """Redact secrets anywhere in the serialized event before it leaves."""
    from utils.observability import redact

    def walk(node: Any) -> Any:
        if isinstance(node, str):
            return redact(node)
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    try:
        return walk(event)
    except Exception:  # noqa: BLE001
        # A scrubber that throws must not become a way to send an unscrubbed
        # event: dropping the report is the safe failure.
        return None


def init_error_tracking(dsn: str, environment: str, release: Optional[str] = None) -> bool:
    """Start Sentry if a DSN is configured. Returns whether it started."""
    global _initialised
    if _initialised:
        return True

    dsn = (dsn or "").strip()
    if not dsn:
        logger.info("SENTRY_DSN not set; error tracking disabled")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
    except ImportError:
        # requirements.ci.txt carries sentry-sdk, but an older image or a local
        # checkout might not. A missing optional dependency should not stop the
        # service from serving requests.
        logger.warning("SENTRY_DSN is set but sentry-sdk is not installed; skipping")
        return False

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release,
        integrations=[StarletteIntegration(), FastApiIntegration()],
        # The 3.x equivalent of send_default_pii=False, plus the AI settings
        # that have no 2.x equivalent. Every entry is off for a reason:
        #   user_info            - who was interviewing
        #   http_bodies          - answers, transcripts, scores
        #   gen_ai               - the prompt IS the job description and the
        #                          answer; this is the critical one
        #   database_query_data  - queries carry user and org ids
        #   stack_frame_variables- 3.x stopped scrubbing locals by default, and
        #                          a frame mid-evaluation holds the transcript
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "graphql": {"document": False, "variables": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": {"mode": "denylist"},
            "http_headers": {
                "request": {
                    "mode": "denylist",
                    "terms": ["authorization", "cookie", "apikey", "-ip", "forwarded"],
                },
            },
            "cookies": {"mode": "denylist", "terms": ["*"]},
            "url_query_params": {
                "mode": "denylist",
                "terms": ["key", "token", "secret", "-ip", "forwarded"],
            },
        },
        # Error reporting only. Performance tracing on a free tier burns the
        # event quota on successful requests, so the first real incident is the
        # one that gets dropped.
        traces_sample_rate=0.0,
        before_send=_scrub,
        max_breadcrumbs=25,
    )
    _initialised = True
    logger.info("error tracking enabled", extra={"environment": environment})
    return True
