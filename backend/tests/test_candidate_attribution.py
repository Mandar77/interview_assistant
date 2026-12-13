"""
The candidate's own view of what the recruiter is told about them.
Location: backend/tests/test_candidate_attribution.py

Run: python tests/test_candidate_attribution.py

GET /assist/attempt/{id} serves a candidate the same attribution object the
recruiter panel gets. These drive the real handler against a real repository
because the two bugs that reached production in this area were both reads
and writes that no module-level test touched.

The assertions worth reading twice are the three states of `available`. A
single percentage would collapse them, and they lead a reviewer to opposite
conclusions:

    available=False            nobody was recording
    available=True, used=False the assistant was there and they refused it
    used=True                  here is how much, and which lines

The middle one is a point in the candidate's favour, and until the route
started passing `assistant_offered` explicitly it was indistinguishable from
the first.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from db import get_repository  # noqa: E402
from models.platform_schemas import PublicUser  # noqa: E402
from services.assist_service import routes as assist  # noqa: E402
from services.comms_service import routes as comms  # noqa: E402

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


AGENT_CODE = (
    "Here is one way to do it:\n\n"
    "```python\n"
    "def two_sum(nums, target):\n"
    "    seen = {}\n"
    "    for index, value in enumerate(nums):\n"
    "        if target - value in seen:\n"
    "            return [seen[target - value], index]\n"
    "        seen[value] = index\n"
    "```\n"
)

#: Byte-identical to the fenced block above. A candidate who pasted it.
PASTED = (
    "def two_sum(nums, target):\n"
    "    seen = {}\n"
    "    for index, value in enumerate(nums):\n"
    "        if target - value in seen:\n"
    "            return [seen[target - value], index]\n"
    "        seen[value] = index\n"
)

#: Same problem, nothing in common with the agent's lines beyond what the
#: significance floor already drops.
OWN_WORK = (
    "def two_sum(numbers, wanted):\n"
    "    for a in range(len(numbers)):\n"
    "        for b in range(a + 1, len(numbers)):\n"
    "            if numbers[a] + numbers[b] == wanted:\n"
    "                return [a, b]\n"
)


def _seed(*, allow_assistant=True, status="submitted", answers=None, turns=()):
    """An org, an assessment, an attempt and its assistant log.

    Unique ids per run: the local repository persists to disk, and fixed ids
    accumulate rows from previous runs until assertions fail for reasons
    that have nothing to do with the code. That has bitten three times.
    """
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    attempt_id = f"att-{suffix}"
    assessment_id = f"ass-{suffix}"
    candidate_id = f"u-{suffix}"

    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen", "sections": [],
        "permissions": {"allow_ai_assistant": allow_assistant},
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
        "assignment_id": f"asg-{suffix}", "candidate_username": f"dana-{suffix}",
        "candidate_user_id": candidate_id, "status": status,
        "overall_score": 72, "proctoring_summary": {},
        "answers": answers if answers is not None else [],
    }))
    for n, (question_id, reply) in enumerate(turns, start=1):
        asyncio.run(repo.insert("ai_interactions", {
            "id": f"turn-{suffix}-{n}", "attempt_id": attempt_id,
            "session_id": f"sess-{suffix}", "candidate_user_id": candidate_id,
            "candidate_username": f"dana-{suffix}", "turn": n, "mode": "agent",
            "question_id": question_id, "message": "write it for me",
            "reply": reply, "redactions": 0,
        }))

    candidate = PublicUser(
        id=candidate_id, username=f"dana-{suffix}",
        email=f"d{suffix}@example.com", role="candidate", org_id=None,
    )
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return attempt_id, candidate, employer


def _get(attempt_id, user):
    return asyncio.run(assist.attempt_usage(attempt_id, user))


def _status(attempt_id, user):
    try:
        _get(attempt_id, user)
    except HTTPException as exc:
        return exc.status_code
    return 200


# ---------------------------------------------------------------------------


def test_a_candidate_sees_their_own_share():
    print("\nThe candidate's own number")
    answers = [{"question_id": "q1", "type": "coding", "code": PASTED}]
    attempt_id, candidate, _ = _seed(
        answers=answers, turns=[("q1", AGENT_CODE)]
    )

    out = _get(attempt_id, candidate)
    check("the assistant reads as available", out["available"] is True, str(out)[:200])
    check("and as used", out["used"] is True, str(out["used"]))
    check("one turn is counted", out["total_turns"] == 1, str(out["total_turns"]))
    check("pasting the agent's block reads as all of it",
          out["overall_agent_share"] == 1.0, str(out["overall_agent_share"]))
    check("which is flagged notable", out["notable"] is True, str(out["notable"]))

    per_q = out["per_question"]
    check("there is one per-question row", len(per_q) == 1, str(len(per_q)))
    if per_q:
        row = per_q[0]
        check("the row names the question", row["question_id"] == "q1", str(row))
        # The lines themselves, not just the number. A share with nothing
        # under it is something a candidate can only accept or deny.
        check("the matching lines are shown", len(row["examples"]) > 0, str(row)[:200])
        check("the shown lines are really in the submission",
              all(e in " ".join(PASTED.split("\n")) or e in PASTED for e in row["examples"]),
              str(row["examples"]))


def test_writing_it_yourself_reads_as_yours():
    print("\nUnaided work, with the assistant open")
    answers = [{"question_id": "q1", "type": "coding", "code": OWN_WORK}]
    attempt_id, candidate, _ = _seed(answers=answers, turns=[("q1", AGENT_CODE)])

    out = _get(attempt_id, candidate)
    check("the share is zero, not null",
          out["overall_agent_share"] == 0.0, str(out["overall_agent_share"]))
    check("and it is not flagged", out["notable"] is False, str(out["notable"]))
    check("no lines are offered as evidence",
          out["per_question"][0]["examples"] == [], str(out["per_question"][0]))


def test_declining_the_assistant_is_visible():
    print("\nThe state that used to be invisible")
    answers = [{"question_id": "q1", "type": "coding", "code": OWN_WORK}]

    offered = _get(*_seed(allow_assistant=True, answers=answers)[:2])
    check("an offered-but-unused assistant reads as available",
          offered["available"] is True, str(offered))
    check("and as not used", offered["used"] is False, str(offered["used"]))

    # The distinction the explicit flag buys. Without it both of these
    # inferred "not available" from an empty log, and a candidate who
    # refused help looked identical to one nobody was watching.
    never = _get(*_seed(allow_assistant=False, answers=answers)[:2])
    check("an assessment with no assistant reads as unavailable",
          never["available"] is False, str(never))
    check("with no share attached",
          never["overall_agent_share"] is None, str(never["overall_agent_share"]))


def test_each_question_is_scored_separately():
    print("\nPer question, not averaged")
    answers = [
        {"question_id": "q1", "type": "coding", "code": PASTED},
        {"question_id": "q2", "type": "coding", "code": OWN_WORK},
    ]
    attempt_id, candidate, _ = _seed(answers=answers, turns=[("q1", AGENT_CODE)])

    out = _get(attempt_id, candidate)
    by_q = {r["question_id"]: r for r in out["per_question"]}
    check("both questions have a row", set(by_q) == {"q1", "q2"}, str(sorted(by_q)))
    check("the pasted one is attributed", by_q["q1"]["agent_share"] == 1.0,
          str(by_q["q1"]["agent_share"]))
    # The point of per-question: an overall average would put this at ~0.5
    # and tell the candidate nothing about which answer to account for.
    check("the self-written one is not", by_q["q2"]["agent_share"] == 0.0,
          str(by_q["q2"]["agent_share"]))


def test_it_is_not_available_mid_attempt():
    print("\nNot while they are still working")
    answers = [{"question_id": "q1", "type": "coding", "code": PASTED}]
    attempt_id, candidate, employer = _seed(
        status="started", answers=answers, turns=[("q1", AGENT_CODE)]
    )

    # Live, this is a score to optimise against, and the optimisation is
    # renaming variables rather than understanding the code.
    check("a candidate mid-attempt gets 409",
          _status(attempt_id, candidate) == 409, str(_status(attempt_id, candidate)))
    # The employer is already watching the attempt in real time through the
    # proctoring feed; withholding this from them protects nothing.
    check("the employer may still read it",
          _status(attempt_id, employer) == 200, str(_status(attempt_id, employer)))


def test_it_is_only_your_own_attempt():
    print("\nOwnership")
    attempt_id, _, _ = _seed()
    _, stranger, _ = _seed()

    check("another candidate is refused", _status(attempt_id, stranger) == 403,
          str(_status(attempt_id, stranger)))

    outsider = PublicUser(
        id="e-x", username="other-recruiter", email="o@example.com",
        role="employer_admin", org_id="some-other-org",
    )
    check("another org's recruiter is refused", _status(attempt_id, outsider) == 403,
          str(_status(attempt_id, outsider)))

    _, candidate, _ = _seed()
    check("an unknown attempt is a 404", _status("no-such-attempt", candidate) == 404,
          str(_status("no-such-attempt", candidate)))


def test_both_sides_are_told_the_same_thing():
    print("\nNo drift between the two views")
    answers = [{"question_id": "q1", "type": "coding", "code": PASTED}]
    attempt_id, candidate, employer = _seed(
        answers=answers, turns=[("q1", AGENT_CODE)]
    )

    mine = _get(attempt_id, candidate)
    theirs = asyncio.run(comms.candidate_detail(attempt_id, employer))["ai_usage"]
    # Not "roughly agrees": the same object. A candidate shown a softened
    # version of the recruiter's number cannot answer the real one.
    check("the candidate is shown exactly the recruiter's object",
          mine == theirs, f"{mine} != {theirs}")


def test_a_missing_assessment_does_not_over_claim():
    print("\nWhen the assessment is gone")
    answers = [{"question_id": "q1", "type": "coding", "code": OWN_WORK}]
    attempt_id, candidate, _ = _seed(allow_assistant=True, answers=answers)
    asyncio.run(get_repository().delete("assessments", _assessment_of(attempt_id)))

    out = _get(attempt_id, candidate)
    # Falls back to inferring from the log. With no turns that is "not
    # available" -- the wrong answer, but the conservative one: it declines
    # to report a share rather than claiming unaided work on evidence that
    # no longer exists.
    check("it reports not-available rather than guessing",
          out["available"] is False, str(out))


def _assessment_of(attempt_id):
    return asyncio.run(get_repository().get("attempts", attempt_id))["assessment_id"]


def main():
    print("=" * 70)
    print("CANDIDATE-FACING ATTRIBUTION")
    print("=" * 70)
    test_a_candidate_sees_their_own_share()
    test_writing_it_yourself_reads_as_yours()
    test_declining_the_assistant_is_visible()
    test_each_question_is_scored_separately()
    test_it_is_not_available_mid_attempt()
    test_it_is_only_your_own_attempt()
    test_both_sides_are_told_the_same_thing()
    test_a_missing_assessment_does_not_over_claim()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
