"""
Recruiter routes, driven as routes.
Location: backend/tests/test_recruiter_routes.py

Run: python tests/test_recruiter_routes.py

Why this file exists
--------------------
Two bugs reached production in a row because the suite tested the modules
under a route and never the route itself:

* every assistant turn went unlogged, because the interaction record carried
  no `id` and `repo.insert` refuses one without it;
* a recruiter who changed their verdict got a 500, because the decision was
  written with `insert` and the decision id IS the attempt id.

Both passed every local test. The second is the more instructive: it worked
in memory, where `insert` overwrote silently, and failed against Postgres,
where the primary key did its job. The test fake appended unconditionally,
so it was kinder than the real database on the one behaviour that mattered.

So these drive the real handlers against a real repository and assert on
what comes back out of it. Nothing here mocks the thing under test.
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
from services.comms_service import routes as comms  # noqa: E402

_passed = _failed = 0


def check(name, ok, detail=""):
    global _passed, _failed
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


def _seed():
    """An org, an employer, a submitted attempt. Unique per run.

    Unique because the local repository persists to disk: fixed ids
    accumulate rows from previous runs and assertions start failing for
    reasons unrelated to the code. That has now bitten twice.
    """
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    attempt_id = f"att-{suffix}"

    asyncio.run(repo.insert("assessments", {
        "id": f"ass-{suffix}", "org_id": org, "title": "Screen",
        "sections": [], "permissions": {},
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": f"ass-{suffix}",
        "assignment_id": f"asg-{suffix}", "candidate_username": "dana",
        "candidate_user_id": f"u-{suffix}", "status": "submitted",
        "overall_score": 72, "answers": [], "proctoring_summary": {},
    }))
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return attempt_id, employer, org


def test_a_verdict_can_be_changed():
    print("\nChanging a verdict")
    attempt_id, employer, _ = _seed()
    Req = comms.DecisionRequest

    first = asyncio.run(comms.record_decision(
        Req(attempt_id=attempt_id, verdict="advance", send_email=False), employer))
    check("the first verdict is recorded",
          (first.get("decision") or {}).get("verdict") == "advance", str(first)[:160])

    # The production bug. insert() hit the primary key on the second write
    # and the recruiter got a 500; in memory it overwrote and looked fine.
    second = None
    error = None
    try:
        second = asyncio.run(comms.record_decision(
            Req(attempt_id=attempt_id, verdict="reject", send_email=False), employer))
    except Exception as exc:  # noqa: BLE001
        error = exc
    check("changing it does not raise", error is None, repr(error))
    check("the new verdict is returned",
          second is not None and (second.get("decision") or {}).get("verdict") == "reject",
          str(second)[:160])

    stored = asyncio.run(get_repository().get("decisions", attempt_id))
    check("the stored decision is the new one",
          stored is not None and stored.get("verdict") == "reject", str(stored))
    check("there is still exactly one decision for the attempt",
          len(asyncio.run(get_repository().find("decisions", where={"attempt_id": attempt_id}))) == 1)

    # And a third time, because "works once more" is not the same as idempotent.
    third = asyncio.run(comms.record_decision(
        Req(attempt_id=attempt_id, verdict="advance", send_email=False), employer))
    check("it can be changed again",
          (third.get("decision") or {}).get("verdict") == "advance", str(third)[:120])


def test_a_decision_needs_an_attempt_in_your_org():
    print("\nOwnership")
    attempt_id, employer, _ = _seed()
    Req = comms.DecisionRequest

    stranger = PublicUser(
        id="e-other", username="other", email="o@example.com",
        role="employer_admin", org_id="some-other-org",
    )
    denied = None
    try:
        asyncio.run(comms.record_decision(
            Req(attempt_id=attempt_id, verdict="advance", send_email=False), stranger))
    except HTTPException as exc:
        denied = exc
    check("another org cannot decide on your candidate",
          denied is not None and denied.status_code == 404,
          str(getattr(denied, "status_code", None)))

    missing = None
    try:
        asyncio.run(comms.record_decision(
            Req(attempt_id="no-such-attempt", verdict="advance", send_email=False), employer))
    except HTTPException as exc:
        missing = exc
    check("an unknown attempt is a 404, not a crash",
          missing is not None and missing.status_code == 404)


def test_the_panel_reads_what_the_route_wrote():
    print("\nList and detail")
    attempt_id, employer, _ = _seed()
    Req = comms.DecisionRequest
    asyncio.run(comms.record_decision(
        Req(attempt_id=attempt_id, verdict="advance", send_email=False), employer))

    rows = asyncio.run(comms.list_candidates(None, employer))
    mine = [r for r in rows if r["attempt_id"] == attempt_id]
    check("the attempt appears in the panel", len(mine) == 1, str(len(mine)))
    if mine:
        row = mine[0]
        check("the verdict is carried", row.get("verdict") == "advance", str(row.get("verdict")))
        check("integrity travels with it", "integrity" in row, str(sorted(row)))
        check("so does ai usage", "ai_usage" in row, str(sorted(row)))
        # No assistant was offered on this seeded assessment, and that must
        # not read as "wrote it all themselves".
        check("an attempt with no assistant reads as unavailable",
              row["ai_usage"]["available"] is False, str(row["ai_usage"]))

    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("detail returns the attempt", detail["attempt"]["id"] == attempt_id)
    check("detail carries integrity", "integrity" in detail)
    check("detail carries ai usage", "ai_usage" in detail)
    check("detail carries the decision",
          (detail.get("decision") or {}).get("verdict") == "advance",
          str(detail.get("decision")))


def test_another_orgs_attempt_is_not_readable():
    print("\nCross-org reads")
    attempt_id, _, _ = _seed()
    stranger = PublicUser(
        id="e-other", username="other", email="o@example.com",
        role="employer_admin", org_id="some-other-org",
    )
    denied = None
    try:
        asyncio.run(comms.candidate_detail(attempt_id, stranger))
    except HTTPException as exc:
        denied = exc
    check("detail refuses another org", denied is not None and denied.status_code == 404,
          str(getattr(denied, "status_code", None)))

    rows = asyncio.run(comms.list_candidates(None, stranger))
    check("the list does not leak it",
          all(r["attempt_id"] != attempt_id for r in rows), str(len(rows)))


def main():
    print("=" * 70)
    print("RECRUITER ROUTES")
    print("=" * 70)
    test_a_verdict_can_be_changed()
    test_a_decision_needs_an_attempt_in_your_org()
    test_the_panel_reads_what_the_route_wrote()
    test_another_orgs_attempt_is_not_readable()

    print("\n" + "=" * 70)
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
