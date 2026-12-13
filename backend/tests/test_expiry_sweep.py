"""
Closing attempts nobody came back to.
Location: backend/tests/test_expiry_sweep.py

Run: python tests/test_expiry_sweep.py

Expiry was evaluated lazily, on submit. That covers the candidate who runs
over and presses the button anyway, and not the one who closes the laptop
and never returns -- whose attempt sat at "started" for ever, whose
autosaved work was never scored, and whose row showed as in progress weeks
after the window shut.

The sweep is an endpoint rather than a background task because the hosted
container is frozen between requests (1.1s of monotonic time per 15s of
wall clock), so a timer set for five minutes fires an hour late or not at
all. Silently finalising people's work on an unpredictable schedule is not
something to ship.

What these hold:

  * it refuses to run at all with no secret configured. It mutates
    candidate records and triggers scoring, so the failure mode of running
    openly is "anyone on the internet closes every live attempt";
  * it closes from the last autosave, down the SAME path a late manual
    submit uses. Two implementations of "what a finished attempt looks
    like" would drift, and the unattended one is the one that drifts
    quietly;
  * it is bounded, and says how much backlog is left. Each finalisation
    runs the scorer, which for AI-scored questions is a model call on a
    tenth of a CPU;
  * one bad attempt does not stop the sweep, or the next tick hits the same
    one first and the backlog never drains.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402
from datetime import timedelta  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from config.settings import settings  # noqa: E402
from db import get_repository  # noqa: E402
from services.proctoring_service import routes as proctoring  # noqa: E402
from services.proctoring_service.expiry import (  # noqa: E402
    DEFAULT_BATCH,
    MAX_BATCH,
    count_expired,
    find_expired,
)
from services.proctoring_service.timing import iso, utc_now  # noqa: E402

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()
SECRET = "test-cron-secret-value"


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


def _clear_open_attempts():
    """Remove every open attempt before a sweep test runs.

    The local repository persists to disk, so attempts seeded by earlier
    runs -- of this file and of the other route suites -- are still
    "started" with deadlines in the past. The sweep takes the oldest first,
    so a batch of five filled with other runs' rows and never reached the
    one under test. Starting from a known state is the only way these
    assertions mean anything.
    """
    repo = get_repository()
    for row in asyncio.run(repo.find("attempts", where={"status": "started"})):
        asyncio.run(repo.delete("attempts", row["id"]))


def _attempt(minutes_ago=None, status="started", answers=None, assessment_id=None):
    """An attempt row. minutes_ago=None means no deadline at all."""
    suffix = uuid.uuid4().hex[:8]
    row = {
        "id": f"att-{suffix}",
        "status": status,
        "assessment_id": assessment_id or f"ass-{suffix}",
        "assignment_id": f"asg-{suffix}",
        "org_id": "org-1",
        "candidate_username": "dana",
        "autosaved_answers": answers or [],
        "answers": [],
        "proctoring_summary": {},
    }
    if minutes_ago is not None:
        row["deadline"] = iso(utc_now() - timedelta(minutes=minutes_ago))
    return row


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

def test_what_counts_as_due():
    print("\nSelecting")
    past = _attempt(minutes_ago=10)
    future = _attempt(minutes_ago=-30)  # deadline in the future
    submitted = _attempt(minutes_ago=10, status="submitted")
    no_deadline = _attempt(minutes_ago=None)

    due = find_expired([past, future, submitted, no_deadline])
    ids = [a["id"] for a in due]

    check("a closed window is due", past["id"] in ids, str(ids))
    check("an open window is not", future["id"] not in ids, str(ids))
    check("an already-submitted attempt is not", submitted["id"] not in ids, str(ids))
    # is_past_grace fails open on an unreadable deadline. Sweeping those
    # would close attempts whose window we cannot prove has ended.
    check("an attempt with no deadline is never swept",
          no_deadline["id"] not in ids, str(ids))

    garbage = _attempt(minutes_ago=10)
    garbage["deadline"] = "not a date"
    check("an unparseable deadline is not swept",
          garbage["id"] not in [a["id"] for a in find_expired([garbage])])


def test_oldest_first():
    print("\nOrdering")
    newest = _attempt(minutes_ago=1)
    middle = _attempt(minutes_ago=30)
    oldest = _attempt(minutes_ago=600)

    due = find_expired([newest, middle, oldest], limit=2)
    # A backlog should drain in the order the windows actually shut, not in
    # whatever order the store happens to return.
    check("the oldest deadline goes first", due[0]["id"] == oldest["id"])
    check("then the next oldest", due[1]["id"] == middle["id"])
    check("the batch limit is respected", len(due) == 2, str(len(due)))


def test_the_batch_is_bounded():
    print("\nBounding")
    many = [_attempt(minutes_ago=10 + i) for i in range(60)]
    check("the default batch is small", len(find_expired(many)) == DEFAULT_BATCH,
          str(len(find_expired(many))))
    # Each finalisation runs the scorer -- a model call for AI-scored
    # questions -- on a tenth of a CPU.
    check("an absurd limit is capped", len(find_expired(many, limit=10_000)) == MAX_BATCH)
    check("zero still returns one rather than nothing", len(find_expired(many, limit=0)) >= 1)

    # The count must NOT be capped, or a 200-deep backlog reports as 25 and
    # the operator thinks it is draining.
    check("counting is not capped by the batch size", count_expired(many) == 60,
          str(count_expired(many)))


# ---------------------------------------------------------------------------
# The endpoint
# ---------------------------------------------------------------------------

def _run(**kwargs):
    return asyncio.run(proctoring.expire_abandoned_attempts(**kwargs))


def test_it_refuses_without_a_secret():
    print("\nAuthorisation")
    original = settings.cron_secret
    try:
        settings.cron_secret = ""
        refused = None
        try:
            _run(x_cron_secret="anything")
        except HTTPException as exc:
            refused = exc
        # Fail closed. This mutates candidate records and triggers scoring.
        check("with no secret configured it refuses entirely",
              refused is not None and refused.status_code == 503,
              str(getattr(refused, "status_code", None)))
        check("and says why", refused is not None and "CRON_SECRET" in refused.detail,
              str(getattr(refused, "detail", "")))

        settings.cron_secret = SECRET
        for bad in ("", "wrong", SECRET[:-1], SECRET + "x"):
            denied = None
            try:
                _run(x_cron_secret=bad)
            except HTTPException as exc:
                denied = exc
            check(f"{bad!r} is rejected",
                  denied is not None and denied.status_code == 401,
                  str(getattr(denied, "status_code", None)))
    finally:
        settings.cron_secret = original


def test_it_closes_an_abandoned_attempt():
    print("\nSweeping")
    repo = get_repository()
    original = settings.cron_secret
    settings.cron_secret = SECRET
    try:
        _clear_open_attempts()
        suffix = uuid.uuid4().hex[:8]
        assessment_id = f"ass-{suffix}"
        asyncio.run(repo.insert("assessments", {
            "id": assessment_id, "org_id": "org-1", "title": "Screen",
            "sections": [{"id": "s1", "title": "S", "questions": [
                {"id": "q1", "type": "video_answer", "prompt": "Why?",
                 "expected_duration_mins": 5, "scoring_mode": "manual", "max_score": 10},
            ]}],
            "permissions": {},
        }))
        abandoned = _attempt(
            minutes_ago=90,
            assessment_id=assessment_id,
            answers=[{"question_id": "q1", "type": "video_answer",
                      "transcript": "what I had when I walked away"}],
        )
        asyncio.run(repo.insert("attempts", abandoned))

        result = _run(x_cron_secret=SECRET)
        check("it reports what it closed", abandoned["id"] in result["closed"],
              str(result)[:200])

        stored = asyncio.run(repo.get("attempts", abandoned["id"]))
        check("the attempt is submitted", stored.get("status") == "submitted",
              str(stored.get("status")))
        # Marked, so a recruiter sees work cut short rather than a
        # submission that never came.
        check("and flagged as expired", stored.get("expired") is True)
        check("it has a submission timestamp", bool(stored.get("submitted_at")))
        # Same path as a late manual submit: the autosave is what gets scored.
        scored = (stored.get("answers") or [{}])[0].get("transcript")
        check("the autosave was scored", scored == "what I had when I walked away",
              str(scored))
        check("a score was recorded", stored.get("overall_score") is not None)

        # Idempotent: the next tick must not find it again.
        second = _run(x_cron_secret=SECRET)
        check("a second sweep does not re-close it",
              abandoned["id"] not in second["closed"], str(second["closed"]))
    finally:
        settings.cron_secret = original


def test_it_leaves_live_attempts_alone():
    print("\nLeaving live work alone")
    repo = get_repository()
    original = settings.cron_secret
    settings.cron_secret = SECRET
    try:
        _clear_open_attempts()
        live = _attempt(minutes_ago=-45)  # 45 minutes still to go
        asyncio.run(repo.insert("attempts", live))
        result = _run(x_cron_secret=SECRET)
        # Closing someone's attempt while they are working in it is the
        # worst thing this endpoint could do.
        check("an attempt still in its window is untouched",
              live["id"] not in result["closed"], str(result["closed"]))
        stored = asyncio.run(repo.get("attempts", live["id"]))
        check("its status is unchanged", stored.get("status") == "started")
    finally:
        settings.cron_secret = original


def test_one_bad_attempt_does_not_stop_the_sweep():
    print("\nResilience")
    repo = get_repository()
    original = settings.cron_secret
    settings.cron_secret = SECRET
    try:
        _clear_open_attempts()
        # An attempt whose assessment has vanished. Previously this would
        # raise and the sweep would stop; the next tick hits the same one
        # first and the backlog never drains.
        orphan = _attempt(minutes_ago=200, assessment_id="no-such-assessment")
        asyncio.run(repo.insert("attempts", orphan))

        suffix = uuid.uuid4().hex[:8]
        good_assessment = f"ass-{suffix}"
        asyncio.run(repo.insert("assessments", {
            "id": good_assessment, "org_id": "org-1", "title": "Screen",
            "sections": [], "permissions": {},
        }))
        good = _attempt(minutes_ago=150, assessment_id=good_assessment)
        asyncio.run(repo.insert("attempts", good))

        result = _run(x_cron_secret=SECRET, limit=10)
        check("the healthy attempt still closes", good["id"] in result["closed"],
              str(result)[:200])
        check("the orphan is reported, not swallowed",
              any(f.get("attempt_id") == orphan["id"] for f in result["failed"]),
              str(result["failed"]))
        check("with a reason", any("assessment" in str(f.get("reason", "")).lower()
                                   for f in result["failed"]), str(result["failed"]))
        stored = asyncio.run(repo.get("attempts", orphan["id"]))
        check("the orphan is left open rather than scored against nothing",
              stored.get("status") == "started", str(stored.get("status")))
    finally:
        settings.cron_secret = original


def test_a_raising_finalise_does_not_stop_the_sweep():
    """The except block, actually exercised.

    The orphan test above never reaches it: a missing assessment is caught
    by an explicit check and `continue`. Mutation testing caught that --
    narrowing `except Exception` to `except ZeroDivisionError` failed
    nothing, which means the handler protecting an unattended sweep had no
    test at all.
    """
    print("\nA finalisation that blows up")
    from unittest.mock import patch

    repo = get_repository()
    original = settings.cron_secret
    settings.cron_secret = SECRET
    try:
        _clear_open_attempts()
        suffix = uuid.uuid4().hex[:8]
        assessment_id = f"ass-{suffix}"
        asyncio.run(repo.insert("assessments", {
            "id": assessment_id, "org_id": "org-1", "title": "S",
            "sections": [], "permissions": {},
        }))
        first = _attempt(minutes_ago=900, assessment_id=assessment_id)
        second = _attempt(minutes_ago=800, assessment_id=assessment_id)
        asyncio.run(repo.insert("attempts", first))
        asyncio.run(repo.insert("attempts", second))

        real = proctoring._finalise
        calls = {"n": 0}

        async def _explode_once(attempt, assessment, source, *, expired):
            calls["n"] += 1
            if attempt["id"] == first["id"]:
                raise RuntimeError("scorer exploded")
            return await real(attempt, assessment, source, expired=expired)

        with patch.object(proctoring, "_finalise", _explode_once):
            result = _run(x_cron_secret=SECRET, limit=10)

        check("the sweep did not abort", calls["n"] == 2, str(calls["n"]))
        check("the healthy attempt still closed",
              second["id"] in result["closed"], str(result["closed"]))
        check("the failure is reported, not swallowed",
              any(f.get("attempt_id") == first["id"] for f in result["failed"]),
              str(result["failed"]))
        check("with the exception type as the reason",
              any(f.get("reason") == "RuntimeError" for f in result["failed"]),
              str(result["failed"]))
        still_open = asyncio.run(repo.get("attempts", first["id"]))
        check("the failed one is left open for the next tick",
              still_open.get("status") == "started", str(still_open.get("status")))
    finally:
        settings.cron_secret = original


def test_it_reports_the_backlog():
    print("\nBacklog reporting")
    repo = get_repository()
    original = settings.cron_secret
    settings.cron_secret = SECRET
    try:
        _clear_open_attempts()
        suffix = uuid.uuid4().hex[:8]
        assessment_id = f"ass-{suffix}"
        asyncio.run(repo.insert("assessments", {
            "id": assessment_id, "org_id": "org-1", "title": "S",
            "sections": [], "permissions": {},
        }))
        for _ in range(4):
            asyncio.run(repo.insert("attempts", _attempt(
                minutes_ago=300, assessment_id=assessment_id)))

        result = _run(x_cron_secret=SECRET, limit=2)
        check("only the batch is closed", len(result["closed"]) == 2, str(result["closed"]))
        # The caller needs to know one tick was not enough.
        check("the remaining backlog is reported", result["remaining"] >= 2,
              str(result["remaining"]))
        check("the limit is echoed back", result["batch_limit"] == 2, str(result))
    finally:
        settings.cron_secret = original


def main():
    print("=" * 70)
    print("EXPIRY SWEEP")
    print("=" * 70)
    test_what_counts_as_due()
    test_oldest_first()
    test_the_batch_is_bounded()
    test_it_refuses_without_a_secret()
    test_it_closes_an_abandoned_attempt()
    test_it_leaves_live_attempts_alone()
    test_one_bad_attempt_does_not_stop_the_sweep()
    test_a_raising_finalise_does_not_stop_the_sweep()
    test_it_reports_the_backlog()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
