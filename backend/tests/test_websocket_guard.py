"""
WebSocket admission tests.
Location: backend/tests/test_websocket_guard.py

Run: python tests/test_websocket_guard.py

The speech stream accepted any connection, from any origin, in any number,
with a client-chosen session id. None of the HTTP protections apply: Starlette's
BaseHTTPMiddleware only sees the "http" scope, so the rate limiter never runs
for a WebSocket. "We have rate limiting" was true and irrelevant here.

The connection-release test is the one that matters most. A cap whose counter
only climbs is worse than no cap: the endpoint stops accepting anyone after
fifty lifetime connections, and the resulting outage looks exactly like the
attack the cap was meant to stop.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402

logging.disable(logging.WARNING)

from utils import ws_guard  # noqa: E402
from utils.ws_guard import admit, origin_allowed, release, stats  # noqa: E402

ALLOWED = [
    "http://localhost:5173",
    "https://interview-assistant-8sl.pages.dev",
]

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name} {detail}")


class FakeWS:
    """Just enough WebSocket for the guard: headers, client, close()."""

    def __init__(self, origin=None, ip="203.0.113.5"):
        self.headers = {}
        if origin is not None:
            self.headers["origin"] = origin
        self.client = type("C", (), {"host": ip})()
        self.closed_with = None

    async def close(self, code=1000, reason=""):
        self.closed_with = (code, reason)


def reset():
    ws_guard._per_ip.clear()
    ws_guard._total = 0


def main() -> int:
    print("\n[WS] origin checks")
    check("an allowed origin passes", origin_allowed("http://localhost:5173", ALLOWED))
    check("the deployed origin passes", origin_allowed("https://interview-assistant-8sl.pages.dev", ALLOWED))
    check("an evil origin is refused", not origin_allowed("https://evil.example.com", ALLOWED))
    # The attack this blocks: a page the user visits opening sockets from their
    # browser. CORS does not apply to WebSockets, so without this it connects.
    check("a lookalike origin is refused", not origin_allowed("https://interview-assistant-8sl.pages.dev.evil.com", ALLOWED))
    check("scheme must match too", not origin_allowed("http://interview-assistant-8sl.pages.dev", ALLOWED))
    # Native clients, curl and tests send no Origin, and only a browser is
    # forced to send a truthful one.
    check("a missing origin is allowed", origin_allowed(None, ALLOWED))
    check("a malformed origin is refused", not origin_allowed("not a url", ALLOWED))

    print("\n[WS] admission")
    reset()
    active = {}
    ws = FakeWS(origin="http://localhost:5173")
    check("an allowed client is admitted", asyncio.run(admit(ws, ALLOWED, "s1", active)))

    evil = FakeWS(origin="https://evil.example.com")
    ok = asyncio.run(admit(evil, ALLOWED, "s2", active))
    check("a cross-origin client is refused", not ok)
    check("refusal uses the policy close code", evil.closed_with and evil.closed_with[0] == 1008, str(evil.closed_with))

    print("\n[WS] duplicate session ids")
    reset()
    active = {"live-session": object()}
    dup = FakeWS(origin="http://localhost:5173")
    ok = asyncio.run(admit(dup, ALLOWED, "live-session", active))
    check("a duplicate session id is refused", not ok)
    check("it does not clobber the live session", "live-session" in active)

    print("\n[WS] connection caps")
    reset()
    active = {}
    admitted = 0
    for i in range(ws_guard.MAX_CONNECTIONS_PER_IP + 3):
        w = FakeWS(origin="http://localhost:5173", ip="198.51.100.9")
        if asyncio.run(admit(w, ALLOWED, f"sess-{i}", active)):
            admitted += 1
    check(
        "per-IP cap is enforced",
        admitted == ws_guard.MAX_CONNECTIONS_PER_IP,
        f"admitted {admitted}, cap {ws_guard.MAX_CONNECTIONS_PER_IP}",
    )

    other = FakeWS(origin="http://localhost:5173", ip="198.51.100.10")
    check("a different IP is unaffected", asyncio.run(admit(other, ALLOWED, "other", active)))

    print("\n[WS] slots are returned")
    reset()
    active = {}
    w = FakeWS(origin="http://localhost:5173", ip="192.0.2.7")
    asyncio.run(admit(w, ALLOWED, "x", active))
    check("the counter went up", stats()["total"] == 1, str(stats()))
    release(w)
    check("the counter came back down", stats()["total"] == 0, str(stats()))

    # The failure mode this guards against: counters that only climb turn the
    # cap into a slow self-inflicted outage.
    reset()
    active = {}
    for i in range(ws_guard.MAX_CONNECTIONS_PER_IP * 4):
        w = FakeWS(origin="http://localhost:5173", ip="192.0.2.8")
        admitted_ok = asyncio.run(admit(w, ALLOWED, f"cycle-{i}", active))
        if admitted_ok:
            release(w)
    final = FakeWS(origin="http://localhost:5173", ip="192.0.2.8")
    check(
        "connect/disconnect cycles do not exhaust the cap",
        asyncio.run(admit(final, ALLOWED, "final", active)),
        str(stats()),
    )

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
