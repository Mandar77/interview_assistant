"""
Bounded-concurrency tests.
Location: backend/tests/test_concurrency.py

Run: python tests/test_concurrency.py

Production symptom these exist for: question generation failed about two
times in five -- one 503 served instantly, one 502 after 21 s -- while
/health answered 200 in 0.2 s throughout. The handler is a sync `def`, so
FastAPI ran it in the 40-thread anyio pool, and forty simultaneous model
calls is not something a 512 MB / 0.1-CPU box survives.

The three properties worth holding:

  * the gate admits at most `limit` callers at once. A cap that is off by one
    under contention is not a cap;
  * it RELEASES. A gate whose counter only climbs is worse than no gate: the
    endpoint stops serving anyone after `limit` lifetime requests, and that
    outage looks exactly like the overload it was meant to prevent. This is
    the same failure the WebSocket cap was written to avoid, so it is tested
    the same way -- by cycling far more requests through it than the limit;
  * it refuses with 503 and a Retry-After, not 500. "Busy, try again" and
    "this is broken" send a client to different places, and the route's broad
    `except Exception` would happily relabel one as the other.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from utils.concurrency import ConcurrencyGate, _env_int, gate_stats  # noqa: E402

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
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


def test_admits_up_to_the_limit():
    print("\nAdmission")
    gate = ConcurrencyGate("t", limit=2, wait_seconds=5)

    inside = []
    peak = [0]
    lock = threading.Lock()
    release = threading.Event()

    def worker():
        with gate:
            with lock:
                inside.append(1)
                peak[0] = max(peak[0], len(inside))
            release.wait(timeout=5)
            with lock:
                inside.pop()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    # Let both reach the inside of the gate.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and gate.stats().in_flight < 2:
        time.sleep(0.01)

    check("two callers fit a limit of two", gate.stats().in_flight == 2, str(gate.stats()))
    release.set()
    for t in threads:
        t.join(timeout=5)
    check("peak never exceeded the limit", peak[0] == 2, f"peak={peak[0]}")


def test_third_caller_is_held_out():
    print("\nExclusion")
    gate = ConcurrencyGate("t", limit=1, wait_seconds=5)
    release = threading.Event()
    entered = threading.Event()

    def holder():
        with gate:
            entered.set()
            release.wait(timeout=5)

    t = threading.Thread(target=holder)
    t.start()
    entered.wait(timeout=3)

    # A second caller must not get in while the first holds the only slot.
    got_in = threading.Event()

    def contender():
        with gate:
            got_in.set()

    c = threading.Thread(target=contender)
    c.start()
    check("a second caller is blocked while the slot is held", not got_in.wait(timeout=0.5))

    release.set()
    t.join(timeout=5)
    check("it is admitted as soon as the slot frees", got_in.wait(timeout=3))
    c.join(timeout=5)


def test_refuses_with_503_not_500():
    print("\nRefusal")
    # wait_seconds=0 so the test does not sleep: the gate is full and the
    # caller gives up immediately.
    gate = ConcurrencyGate("t", limit=1, wait_seconds=0)
    release = threading.Event()
    entered = threading.Event()

    def holder():
        with gate:
            entered.set()
            release.wait(timeout=5)

    t = threading.Thread(target=holder)
    t.start()
    entered.wait(timeout=3)

    raised = None
    try:
        with gate:
            pass
    except HTTPException as exc:
        raised = exc

    check("refusal raises HTTPException", isinstance(raised, HTTPException))
    check("status is 503, not 500", raised is not None and raised.status_code == 503,
          f"status={getattr(raised, 'status_code', None)}")
    check("carries Retry-After", raised is not None and "Retry-After" in (raised.headers or {}),
          str(getattr(raised, "headers", None)))
    # The candidate reads this. It must not suggest their input was the problem.
    detail = (raised.detail if raised else "").lower()
    check("says the server is busy, not that the request was bad", "busy" in detail, detail)
    check("tells them to retry", "try again" in detail, detail)

    release.set()
    t.join(timeout=5)


def test_slots_are_returned():
    print("\nRelease (the failure mode that matters most)")
    gate = ConcurrencyGate("t", limit=2, wait_seconds=1)

    # Far more sequential passes than the limit. A gate that leaks a slot per
    # call is exhausted long before this finishes.
    for _ in range(50):
        with gate:
            pass

    check("in_flight returns to zero", gate.stats().in_flight == 0, str(gate.stats()))
    check("50 sequential passes through a limit of 2 all succeeded",
          gate.stats().admitted == 50, str(gate.stats()))
    check("nothing was refused", gate.stats().rejected == 0, str(gate.stats()))


def test_slot_returned_when_the_body_raises():
    print("\nRelease on error")
    gate = ConcurrencyGate("t", limit=1, wait_seconds=1)

    # A handler that raises -- a model timeout, a provider 500 -- must not
    # take the slot with it. This is how a gate silently becomes a deadlock.
    for _ in range(5):
        try:
            with gate:
                raise RuntimeError("provider exploded")
        except RuntimeError:
            pass

    check("in_flight is zero after five failures", gate.stats().in_flight == 0, str(gate.stats()))
    admitted_after = []
    with gate:
        admitted_after.append(True)
    check("the gate still admits after repeated failures", admitted_after == [True])


def test_counters_feed_health():
    print("\nTelemetry")
    gate = ConcurrencyGate("t", limit=1, wait_seconds=0)
    with gate:
        pass
    s = gate.stats()
    check("admitted is counted", s.admitted == 1, str(s))
    check("peak_in_flight is recorded", s.peak_in_flight == 1, str(s))

    # The shape /health publishes.
    published = gate_stats()
    check("the llm gate is published", "llm" in published, str(published.keys()))
    expected = {"limit", "in_flight", "waiting", "admitted", "rejected",
                "peak_in_flight", "peak_wait_seconds"}
    check("every counter is present", set(published["llm"]) == expected,
          str(set(published["llm"]) ^ expected))
    check("the published value is JSON-friendly",
          all(isinstance(v, (int, float)) for v in published["llm"].values()),
          str(published["llm"]))


def test_env_parsing_survives_nonsense():
    print("\nConfiguration")
    # A typo in a dashboard env var must not take the service down, and must
    # not silently disable the cap either.
    os.environ["IA_TEST_GATE"] = "not-a-number"
    check("non-numeric falls back to the default", _env_int("IA_TEST_GATE", 2) == 2)
    os.environ["IA_TEST_GATE"] = "0"
    check("zero is clamped to the minimum, not treated as unlimited",
          _env_int("IA_TEST_GATE", 2) == 1)
    os.environ["IA_TEST_GATE"] = "-5"
    check("negative is clamped to the minimum", _env_int("IA_TEST_GATE", 2) == 1)
    os.environ["IA_TEST_GATE"] = "8"
    check("a valid value is honoured", _env_int("IA_TEST_GATE", 2) == 8)
    del os.environ["IA_TEST_GATE"]
    check("an unset var uses the default", _env_int("IA_TEST_GATE", 2) == 2)


def test_limit_is_never_zero():
    print("\nSafety")
    # A limit of zero is a permanently closed gate -- a total outage dressed
    # up as a capacity setting.
    check("a limit of 0 becomes 1", ConcurrencyGate("t", limit=0, wait_seconds=0).limit == 1)
    check("a negative limit becomes 1", ConcurrencyGate("t", limit=-3, wait_seconds=0).limit == 1)
    check("a negative wait becomes 0",
          ConcurrencyGate("t", limit=1, wait_seconds=-1).wait_seconds == 0)


def test_the_real_route_returns_a_cors_bearing_503():
    """The whole point of the fix, asserted against the real app.

    Two things had to be true and neither was free:

    1. The route's `except Exception` must not relabel the gate's 503 as an
       internal 500. It catches everything, and HTTPException is an Exception.
    2. The 503 must carry CORS headers. The failure this replaces was a
       platform-generated 502 with no headers, which the browser reported as
       "blocked by CORS policy: No 'Access-Control-Allow-Origin' header" --
       sending whoever read it to debug the one subsystem that was fine. An
       app-generated response travels back out through CORSMiddleware, so it
       arrives labelled honestly.
    """
    print("\nThe real route")
    from fastapi.testclient import TestClient

    import app as app_module
    from utils.concurrency import LLM_GATE

    origin = "http://localhost:5173"
    client = TestClient(app_module.app)

    # Hold every slot so the next caller is refused without waiting. Acquired
    # directly rather than by racing real requests: the question under test is
    # what the route does when the gate is full, not whether threads interleave.
    held = []
    try:
        for _ in range(LLM_GATE.limit):
            assert LLM_GATE._sem.acquire(timeout=2)
            held.append(True)

        original_wait = LLM_GATE.wait_seconds
        LLM_GATE.wait_seconds = 0
        try:
            res = client.post(
                "/api/v1/questions/generate",
                json={
                    "job_description": "Senior Python engineer, FastAPI, Postgres.",
                    "interview_type": "technical",
                    "difficulty": "medium",
                    "num_questions": 1,
                },
                headers={"Origin": origin},
            )
        finally:
            LLM_GATE.wait_seconds = original_wait
    finally:
        for _ in held:
            LLM_GATE._sem.release()

    check("a saturated gate answers 503, not 500", res.status_code == 503,
          f"got {res.status_code}: {res.text[:200]}")
    check("Retry-After reaches the client", "retry-after" in {k.lower() for k in res.headers},
          str(dict(res.headers)))
    check("the 503 carries Access-Control-Allow-Origin",
          res.headers.get("access-control-allow-origin") == origin,
          str(dict(res.headers)))
    body = res.json().get("detail", "") if res.headers.get("content-type", "").startswith("application/json") else res.text
    check("the body explains it is a capacity problem", "busy" in body.lower(), body[:200])

    # And the gate is intact afterwards: a refusal must not leak a slot.
    check("no slot was leaked by the refusal", LLM_GATE.stats().in_flight == 0,
          str(LLM_GATE.stats()))


def test_health_reports_both_clocks():
    """The two clocks, and why reporting only one was a mistake.

    uptime_seconds was built on time.monotonic() to detect restarts. Against
    the deployed free-tier instance it advanced 1.1s per 15s of wall clock,
    sustained over two minutes, while the in-process gate counters proved the
    process had never restarted -- the platform freezes the container between
    requests. An uptime built on monotonic alone therefore reported 66
    seconds after two minutes of life, which reads as a crash loop that never
    happened.

    So uptime is wall clock, which actually detects restarts, and the
    monotonic figure is published beside it as a ratio -- which turned out to
    be the most useful number either clock produces, because it is what
    revealed the real capacity ceiling after memory had been ruled out.
    """
    print("\nHealth telemetry")
    from fastapi.testclient import TestClient
    import app as app_module

    body = TestClient(app_module.app).get("/health").json()

    # The original keys still have to be there: Render's health check, the
    # Docker HEALTHCHECK and the deployed frontend all read this route.
    for key in ("status", "service", "version", "features"):
        check(f"{key} is still present", key in body, str(sorted(body)))
    check("status is unchanged", body["status"] == "healthy", str(body.get("status")))

    check("uptime is reported", isinstance(body.get("uptime_seconds"), (int, float)))
    check("uptime is positive", body["uptime_seconds"] > 0, str(body["uptime_seconds"]))

    capacity = body.get("capacity") or {}
    check("scheduled time is reported", "scheduled_seconds" in capacity, str(sorted(capacity)))
    check("the ratio is reported", "scheduled_ratio" in capacity, str(sorted(capacity)))
    ratio = capacity.get("scheduled_ratio")
    # Capped at 1.0: a clock adjustment can briefly push it over, and a
    # number above 100% reads as a bug rather than a measurement artefact.
    check("the ratio is bounded to 0..1", isinstance(ratio, (int, float)) and 0.0 <= ratio <= 1.0,
          str(ratio))
    check("an unthrottled host reports close to 1", ratio > 0.5, str(ratio))
    check("the gates travel with it", "gates" in capacity and "llm" in capacity["gates"],
          str(sorted(capacity)))


def main():
    print("=" * 70)
    print("BOUNDED CONCURRENCY")
    print("=" * 70)
    test_admits_up_to_the_limit()
    test_third_caller_is_held_out()
    test_refuses_with_503_not_500()
    test_slots_are_returned()
    test_slot_returned_when_the_body_raises()
    test_counters_feed_health()
    test_env_parsing_survives_nonsense()
    test_limit_is_never_zero()
    test_the_real_route_returns_a_cors_bearing_503()
    test_health_reports_both_clocks()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
