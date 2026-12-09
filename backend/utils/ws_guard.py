"""
WebSocket admission control.
Location: backend/utils/ws_guard.py

The speech stream accepted any connection, from any origin, in any number,
with a client-chosen session id. Three separate problems, none of which the
HTTP protections cover -- Starlette's BaseHTTPMiddleware only sees the "http"
scope, so the rate limiter in utils/rate_limit.py never runs for a WebSocket.
That is worth stating plainly, because "we have rate limiting" is otherwise a
reasonable thing to assume.

**Origin.** A browser will happily open a WebSocket from any page to any host;
unlike XHR, the same-origin policy does not block the connection, and CORS
does not apply. So any website a user visits could open streams to this API
from that user's browser. The endpoint is unauthenticated by design, so there
is no session to steal -- but there is a free-tier transcription quota to burn
and an instance to exhaust. Checking Origin against the same allow-list CORS
uses is the standard defence, and it is cheap.

A connection with NO Origin header is allowed: native clients, curl and tests
do not send one, and only a browser is forced to send a truthful one. This
guard is aimed at the browser case, which is the one an attacker can actually
reach through someone else's users.

**Concurrency.** Each connection holds a streaming session in memory on a
512 MB instance. Without a cap, opening connections in a loop is a trivial
denial of service, and it is the kind that costs the attacker nothing.

**Session identity.** `active_sessions[session_id] = session` overwrote any
existing entry, so a second connection quoting a live session id displaced the
first in the bookkeeping. Duplicate ids are now refused rather than silently
clobbering.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Dict, Optional
from urllib.parse import urlparse

from starlette.websockets import WebSocket

logger = logging.getLogger(__name__)

# Per-IP and process-wide. Both are needed: the per-IP cap stops one client,
# the global cap stops a distributed one from taking the instance down.
MAX_CONNECTIONS_PER_IP = 5
MAX_CONNECTIONS_TOTAL = 50

# Close codes. 1008 is "policy violation", which is the honest one for a
# refusal; 1013 is "try again later" for a capacity limit.
CLOSE_POLICY = 1008
CLOSE_TRY_LATER = 1013

_per_ip: Dict[str, int] = defaultdict(int)
_total = 0


def _client_ip(websocket: WebSocket) -> str:
    """Same precedence as the HTTP rate limiter; see utils/rate_limit.py."""
    headers = websocket.headers
    cf = headers.get("cf-connecting-ip")
    if cf:
        return cf.strip()
    xff = headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return websocket.client.host if websocket.client else "unknown"


def origin_allowed(origin: Optional[str], allowed_origins) -> bool:
    """True when this Origin may open a socket.

    Absent Origin is allowed -- see the module docstring. A present but
    unparseable Origin is refused, since a browser always sends a well-formed
    one and anything else is not a case worth accommodating.
    """
    if not origin:
        return True
    if "*" in allowed_origins:
        return True
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if not parsed.scheme or not parsed.netloc:
        return False
    normalised = f"{parsed.scheme}://{parsed.netloc}".lower()
    return any(normalised == a.rstrip("/").lower() for a in allowed_origins)


async def admit(
    websocket: WebSocket,
    allowed_origins,
    session_id: str,
    active_sessions: Dict[str, object],
) -> bool:
    """Decide whether to accept this connection. Closes it if not.

    Returns True when the caller should proceed to accept(). The refusal path
    closes before accepting, so a rejected client never reaches the handler.
    """
    global _total

    origin = websocket.headers.get("origin")
    if not origin_allowed(origin, allowed_origins):
        logger.warning("websocket refused: origin not allowed", extra={"origin": origin})
        await websocket.close(code=CLOSE_POLICY, reason="Origin not allowed")
        return False

    if session_id in active_sessions:
        # Previously this overwrote the live session's bookkeeping entry.
        logger.warning("websocket refused: session id already streaming")
        await websocket.close(code=CLOSE_POLICY, reason="Session already active")
        return False

    ip = _client_ip(websocket)
    if _total >= MAX_CONNECTIONS_TOTAL:
        logger.warning("websocket refused: server at capacity", extra={"total": _total})
        await websocket.close(code=CLOSE_TRY_LATER, reason="Server at capacity")
        return False
    if _per_ip[ip] >= MAX_CONNECTIONS_PER_IP:
        logger.warning("websocket refused: per-client limit", extra={"limit": MAX_CONNECTIONS_PER_IP})
        await websocket.close(code=CLOSE_TRY_LATER, reason="Too many connections")
        return False

    _per_ip[ip] += 1
    _total += 1
    return True


def release(websocket: WebSocket) -> None:
    """Give the slot back. Must run even when the handler raised.

    Without this the counters only ever go up, and the endpoint stops
    accepting anyone after fifty lifetime connections -- a self-inflicted
    outage that looks exactly like the attack this is meant to stop.
    """
    global _total
    ip = _client_ip(websocket)
    if _per_ip.get(ip):
        _per_ip[ip] -= 1
        if _per_ip[ip] <= 0:
            _per_ip.pop(ip, None)
    _total = max(0, _total - 1)


def stats() -> Dict[str, int]:
    return {"total": _total, "distinct_ips": len(_per_ip)}
