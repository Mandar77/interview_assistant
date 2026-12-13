"""
Server-authoritative timing and autosave tests.
Location: backend/tests/test_attempt_timing.py

Run: python tests/test_attempt_timing.py

What was wrong before these existed:

  * an attempt had no deadline. `AssessmentAttempt` carried `started_at` and
    nothing read it, so a "45-minute assessment" could be taken over three
    days;
  * `POST /attempts/start` inserted a NEW attempt on every call, so a page
    refresh minted a fresh clock. Even with a deadline, that alone would have
    made the limit meaningless;
  * answers lived in React state and nowhere else, so a refresh lost
    everything a candidate had written.

The last two interact, and that interaction is the point of this file. A
deadline without autosave is cruel -- running out of time would destroy the
work instead of ending it. Autosave without an idempotent start is useless --
the resumed attempt would be a different attempt. The tests below hold both
halves and the join between them.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
from datetime import timedelta  # noqa: E402

logging.disable(logging.WARNING)

from models.platform_schemas import (  # noqa: E402
    Assessment,
    AssessmentQuestion,
    AssessmentSection,
)
from services.proctoring_service import timing  # noqa: E402
from services.proctoring_service.timing import (  # noqa: E402
    SUBMIT_GRACE_SECONDS,
    clamp_extra_time,
    compute_deadline,
    is_expired,
    is_past_grace,
    iso,
    parse_iso,
    seconds_remaining,
    utc_now,
)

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


def _question(mins):
    return AssessmentQuestion(
        id=f"q{mins}", type="mcq", prompt="?", expected_duration_mins=mins,
        scoring_mode="auto", max_score=5,
    )


def _assessment(**kw):
    return Assessment(
        org_id="org1",
        title="Screen",
        sections=[AssessmentSection(id="s1", title="S", questions=[_question(10), _question(20)])],
        **kw,
    )


# ---------------------------------------------------------------------------


def test_duration_sources():
    print("\nHow long a candidate gets")
    check("an explicit duration wins", _assessment(duration_min=45).total_duration_min() == 45)
    check("otherwise the questions are summed", _assessment().total_duration_min() == 30)

    # An assessment authored before duration_min existed has None, and must
    # still get a real window rather than an unbounded one.
    check("a legacy assessment with no duration still gets a window",
          _assessment(duration_min=None).total_duration_min() == 30)

    # Zero would expire the attempt the instant it was issued, locking the
    # candidate out of their own assessment.
    empty = Assessment(org_id="o", title="t")
    check("an assessment with no questions still yields a future deadline",
          empty.total_duration_min() >= 1, str(empty.total_duration_min()))
    check("an explicit zero is not treated as zero minutes",
          _assessment(duration_min=0).total_duration_min() == 30)
    check("a negative duration falls back rather than going back in time",
          _assessment(duration_min=-10).total_duration_min() == 30)


def test_deadline_arithmetic():
    print("\nDeadlines")
    start = utc_now()
    check("30 minutes is 30 minutes",
          compute_deadline(start, 30) == start + timedelta(minutes=30))
    check("25% extra time adds 25%",
          compute_deadline(start, 40, 0.25) == start + timedelta(minutes=50))
    check("no accommodation changes nothing",
          compute_deadline(start, 40, 0.0) == start + timedelta(minutes=40))
    check("the deadline is always after the start", compute_deadline(start, 1) > start)


def test_accommodation_is_bounded():
    print("\nExtra time")
    # Read from stored data, so it has to survive whatever is in the row.
    check("None means none", clamp_extra_time(None) == 0.0)
    check("negative cannot shorten someone's window", clamp_extra_time(-0.5) == 0.0)
    check("a sane value passes through", clamp_extra_time(0.5) == 0.5)
    check("an absurd value is capped, not honoured",
          clamp_extra_time(10_000) == timing.MAX_EXTRA_TIME_PCT)
    check("a non-numeric value does not raise", clamp_extra_time("lots") == 0.0)
    check("NaN does not become an infinite deadline", clamp_extra_time(float("nan")) == 0.0)


def test_timestamp_round_trip():
    print("\nTimestamps")
    now = utc_now()
    check("iso round-trips", abs((parse_iso(iso(now)) - now).total_seconds()) < 0.001)
    check("iso ends in Z", iso(now).endswith("Z"), iso(now))
    check("an offset form parses", parse_iso("2026-01-02T03:04:05+00:00") is not None)

    # Older rows were written naive by datetime.utcnow().isoformat(). Read as
    # local time they would be hours out, which near a deadline decides
    # whether someone's submission counted.
    naive = parse_iso("2026-01-02T03:04:05")
    check("a legacy naive timestamp is read as UTC, not local",
          naive is not None and naive.utcoffset().total_seconds() == 0, str(naive))

    # A corrupt deadline must not 500 a candidate out of a live attempt.
    check("garbage parses to None rather than raising", parse_iso("not a date") is None)
    check("empty parses to None", parse_iso("") is None)
    check("None parses to None", parse_iso(None) is None)


def test_expiry_fails_open():
    print("\nExpiry")
    now = utc_now()
    future = iso(now + timedelta(minutes=5))
    past = iso(now - timedelta(minutes=5))

    check("a future deadline has not expired", not is_expired(future))
    check("a past deadline has expired", is_expired(past))
    check("seconds remaining counts down", 290 <= seconds_remaining(future) <= 300)
    check("seconds remaining floors at zero", seconds_remaining(past) == 0)

    # Fail open, deliberately. A missing or corrupt deadline locking someone
    # out of an assessment is a worse failure than one unbounded attempt.
    check("no deadline means not expired", not is_expired(None))
    check("no deadline means no countdown", seconds_remaining(None) is None)
    check("a corrupt deadline means not expired", not is_expired("gibberish"))


def test_grace_covers_latency_not_overrun():
    print("\nGrace")
    now = utc_now()
    just_past = iso(now - timedelta(seconds=SUBMIT_GRACE_SECONDS - 5))
    well_past = iso(now - timedelta(seconds=SUBMIT_GRACE_SECONDS + 30))

    check("a submission a few seconds late still counts", not is_past_grace(just_past))
    check("it has still technically expired", is_expired(just_past))
    check("a submission well past the window does not", is_past_grace(well_past))
    check("grace is seconds, not minutes", SUBMIT_GRACE_SECONDS <= 60, str(SUBMIT_GRACE_SECONDS))


# ---------------------------------------------------------------------------
# Lifecycle, against a real repository.
# ---------------------------------------------------------------------------

def _seed():
    """An org, an assessment, an assignment and a candidate, in the repo."""
    from db import get_repository
    from models.platform_schemas import AssessmentAssignment, PublicUser

    repo = get_repository()
    assessment = _assessment(duration_min=30)
    asyncio.run(repo.insert("assessments", assessment.model_dump()))
    assignment = AssessmentAssignment(
        assessment_id=assessment.id, org_id="org1", candidate_username="dana",
        candidate_user_id="u-dana",
    )
    asyncio.run(repo.insert("assignments", assignment.model_dump()))
    user = PublicUser(id="u-dana", username="dana", email="dana@example.com", role="candidate")
    return assessment, assignment, user


def test_start_is_idempotent():
    print("\nStarting an attempt")
    from services.proctoring_service.routes import start_attempt
    from models.platform_schemas import StartAttemptRequest

    _, assignment, user = _seed()
    req = StartAttemptRequest(assignment_id=assignment.id)

    first = asyncio.run(start_attempt(req, user))
    second = asyncio.run(start_attempt(req, user))

    check("a deadline is issued", bool(first.get("deadline")), str(first.get("deadline")))
    check("the countdown is roughly the full window",
          1740 <= (first.get("seconds_remaining") or 0) <= 1800,
          str(first.get("seconds_remaining")))
    check("server_now travels with it, so the browser need not trust its own clock",
          bool(first.get("server_now")))

    # The hole this closes: refresh used to mint a new attempt and a new clock.
    check("restarting returns the SAME attempt", first["attempt_id"] == second["attempt_id"],
          f'{first["attempt_id"]} != {second["attempt_id"]}')
    check("restarting does NOT extend the deadline", first["deadline"] == second["deadline"],
          f'{first["deadline"]} != {second["deadline"]}')
    check("the resumption is reported as one", second.get("resumed") is True)
    check("the first start is not", first.get("resumed") is False)

    # Answer keys must not travel to the candidate either way.
    served = second["assessment"]
    check("the resumed view is still answer-key free", "job_description" not in served)


def test_autosave_round_trip():
    print("\nAutosave")
    from services.proctoring_service.routes import (
        autosave_attempt, start_attempt, AutosaveRequest,
    )
    from models.platform_schemas import AnswerSubmission, StartAttemptRequest

    _, assignment, user = _seed()
    started = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    attempt_id = started["attempt_id"]

    answers = [AnswerSubmission(question_id="q10", type="video_answer", transcript="my working so far")]
    saved = asyncio.run(autosave_attempt(AutosaveRequest(attempt_id=attempt_id, answers=answers), user))
    check("autosave reports when it saved", bool(saved.get("saved_at")))
    check("autosave reports the time left", isinstance(saved.get("seconds_remaining"), int))

    # The whole point: come back and the work is there.
    resumed = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    restored = resumed.get("restored_answers") or []
    check("a resumed attempt carries the saved work back", len(restored) == 1, str(restored))
    check("the answer itself survived",
          restored and restored[0].get("transcript") == "my working so far", str(restored))

    # Last write wins; no history, because event history is the fastest way to
    # fill a 500 MB free-tier database.
    asyncio.run(autosave_attempt(AutosaveRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="revised")],
    ), user))
    again = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    check("the latest snapshot replaces the previous one",
          again["restored_answers"][0]["transcript"] == "revised",
          str(again["restored_answers"]))


def test_expired_submission_scores_the_autosave():
    print("\nRunning out of time")
    from fastapi import HTTPException
    from db import get_repository
    from services.proctoring_service.routes import (
        autosave_attempt, start_attempt, submit_attempt, AutosaveRequest,
    )
    from models.platform_schemas import (
        AnswerSubmission, StartAttemptRequest, SubmitAttemptRequest,
    )

    _, assignment, user = _seed()
    started = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    attempt_id = started["attempt_id"]

    asyncio.run(autosave_attempt(AutosaveRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="what I had when time ran out")],
    ), user))

    # Wind the clock past the window.
    repo = get_repository()
    asyncio.run(repo.update("attempts", attempt_id, {
        "deadline": iso(utc_now() - timedelta(minutes=1)),
    }))

    # Autosaving after the window is refused: the snapshot that counts is
    # already taken.
    refused = None
    try:
        asyncio.run(autosave_attempt(AutosaveRequest(
            attempt_id=attempt_id,
            answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="sneaking one more in")],
        ), user))
    except HTTPException as exc:
        refused = exc
    check("autosave after the deadline is refused",
          refused is not None and refused.status_code == 409,
          str(getattr(refused, "status_code", None)))

    # Submitting late is NOT refused -- that would destroy the work. It scores
    # the last snapshot and marks the attempt expired.
    result = asyncio.run(submit_attempt(SubmitAttemptRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="a much better answer, written late")],
    ), user))

    check("a late submission is accepted, not thrown away", result.get("attempt_id") == attempt_id)
    check("it is flagged as expired", result.get("expired") is True)

    stored = asyncio.run(repo.get("attempts", attempt_id))
    scored = (stored.get("answers") or [{}])[0].get("transcript")
    check("the autosave was scored, not the late payload",
          scored == "what I had when time ran out", str(scored))
    check("the attempt records that it expired", stored.get("expired") is True)


def test_on_time_submission_is_unaffected():
    print("\nFinishing in time")
    from db import get_repository
    from services.proctoring_service.routes import (
        autosave_attempt, start_attempt, submit_attempt, AutosaveRequest,
    )
    from models.platform_schemas import (
        AnswerSubmission, StartAttemptRequest, SubmitAttemptRequest,
    )

    _, assignment, user = _seed()
    started = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    attempt_id = started["attempt_id"]

    asyncio.run(autosave_attempt(AutosaveRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="a rough draft")],
    ), user))

    result = asyncio.run(submit_attempt(SubmitAttemptRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="my final answer")],
    ), user))

    check("not flagged as expired", result.get("expired") is False)
    stored = asyncio.run(get_repository().get("attempts", attempt_id))
    scored = (stored.get("answers") or [{}])[0].get("transcript")
    check("the submitted payload is scored, not the stale autosave",
          scored == "my final answer", str(scored))


def test_a_submitted_attempt_cannot_be_reopened():
    print("\nAfter submission")
    from fastapi import HTTPException
    from services.proctoring_service.routes import (
        autosave_attempt, start_attempt, submit_attempt, AutosaveRequest,
    )
    from models.platform_schemas import (
        AnswerSubmission, StartAttemptRequest, SubmitAttemptRequest,
    )

    _, assignment, user = _seed()
    started = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    attempt_id = started["attempt_id"]
    asyncio.run(submit_attempt(SubmitAttemptRequest(
        attempt_id=attempt_id,
        answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="done")],
    ), user))

    # Re-starting must not hand back a fresh workspace over a finished attempt.
    reopened = None
    try:
        asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))
    except HTTPException as exc:
        reopened = exc
    check("starting again is refused", reopened is not None and reopened.status_code == 409,
          str(getattr(reopened, "status_code", None)))

    saved_after = None
    try:
        asyncio.run(autosave_attempt(AutosaveRequest(
            attempt_id=attempt_id,
            answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="edit after the fact")],
        ), user))
    except HTTPException as exc:
        saved_after = exc
    check("autosaving into a submitted attempt is refused",
          saved_after is not None and saved_after.status_code == 409,
          str(getattr(saved_after, "status_code", None)))


def test_another_candidate_cannot_resume_your_attempt():
    print("\nOwnership")
    from fastapi import HTTPException
    from services.proctoring_service.routes import autosave_attempt, start_attempt, AutosaveRequest
    from models.platform_schemas import AnswerSubmission, PublicUser, StartAttemptRequest

    _, assignment, user = _seed()
    started = asyncio.run(start_attempt(StartAttemptRequest(assignment_id=assignment.id), user))

    intruder = PublicUser(id="u-mal", username="mal", email="mal@example.com", role="candidate")
    denied = None
    try:
        asyncio.run(autosave_attempt(AutosaveRequest(
            attempt_id=started["attempt_id"],
            answers=[AnswerSubmission(question_id="q10", type="video_answer", transcript="not mine")],
        ), intruder))
    except HTTPException as exc:
        denied = exc
    check("someone else cannot autosave into your attempt",
          denied is not None and denied.status_code in (403, 404),
          str(getattr(denied, "status_code", None)))


def main():
    print("=" * 70)
    print("ATTEMPT TIMING AND AUTOSAVE")
    print("=" * 70)
    test_duration_sources()
    test_deadline_arithmetic()
    test_accommodation_is_bounded()
    test_timestamp_round_trip()
    test_expiry_fails_open()
    test_grace_covers_latency_not_overrun()
    test_start_is_idempotent()
    test_autosave_round_trip()
    test_expired_submission_scores_the_autosave()
    test_on_time_submission_is_unaffected()
    test_a_submitted_attempt_cannot_be_reopened()
    test_another_candidate_cannot_resume_your_attempt()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
