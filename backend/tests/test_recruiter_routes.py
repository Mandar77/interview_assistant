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



# ---------------------------------------------------------------------------
# Cross-submission similarity, driven through the routes.
#
# The module is tested on its own in test_similarity.py. What is asserted
# here is the wiring, which is where this codebase's bugs have actually
# lived: the right code reaching the comparison, the starter being
# subtracted, the result reaching the panel, and another org never
# appearing in a match.
# ---------------------------------------------------------------------------

LRU_STARTER = """class LRUCache:
    def __init__(self, capacity):
        pass

    def get(self, key):
        pass
"""

SOLUTION = """class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.store = {}
        self.order = []

    def get(self, key):
        if key not in self.store:
            return -1
        self.order.remove(key)
        self.order.append(key)
        return self.store[key]
"""

COPY = """class LRUCache:
    def __init__(self, capacity):
        # how many we keep
        self.limit = capacity
        self.data = {}
        self.recent = []

    def get(self, key):
        if key not in self.data:
            return -1
        self.recent.remove(key)
        self.recent.append(key)
        return self.data[key]
"""

OTHER = """from collections import OrderedDict


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.cache = OrderedDict()

    def get(self, key):
        if key not in self.cache:
            return -1
        self.cache.move_to_end(key)
        return self.cache[key]
"""


def _seed_cohort(codes, *, allow_ai=False, org=None, assessment_id=None):
    """One assessment with a coding question, and an attempt per code."""
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = org or f"org-{suffix}"
    assessment_id = assessment_id or f"ass-{suffix}"

    if not asyncio.run(repo.get("assessments", assessment_id)):
        asyncio.run(repo.insert("assessments", {
            "id": assessment_id, "org_id": org, "title": "Screen",
            "sections": [{
                "id": "s1", "title": "Core",
                "questions": [{
                    "id": "q1", "type": "coding", "prompt": "LRU cache",
                    "starter_code": {"python": LRU_STARTER},
                }],
            }],
            "permissions": {"allow_ai_assistant": allow_ai},
        }))

    ids = []
    for n, code in enumerate(codes):
        attempt_id = f"att-{suffix}-{n}"
        asyncio.run(repo.insert("attempts", {
            "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
            "assignment_id": f"asg-{suffix}-{n}",
            "candidate_username": f"cand-{suffix}-{n}",
            "candidate_user_id": f"u-{suffix}-{n}", "status": "submitted",
            "overall_score": 70, "proctoring_summary": {},
            "answers": [{"question_id": "q1", "type": "coding",
                         "code": code, "language": "python"}],
        }))
        ids.append(attempt_id)

    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return ids, employer, org, assessment_id


def test_the_panel_surfaces_a_copied_submission():
    print("\nA copy, through the panel")
    ids, employer, _, assessment_id = _seed_cohort([SOLUTION, COPY, OTHER])
    rows = asyncio.run(comms.list_candidates(assessment_id, employer))
    by_id = {r["attempt_id"]: r for r in rows}

    check("every attempt is listed", len(by_id) == 3, str(len(by_id)))
    check("the comparison ran", all(r["compared"] for r in rows), str(rows[0].get("compared")))

    first = by_id[ids[0]]["similarity"]
    second = by_id[ids[1]]["similarity"]
    check("the original is matched", first is not None, str(first))
    check("and so is the copy", second is not None, str(second))
    if first and second:
        check("each names the other",
              first["other_attempt_id"] == ids[1] and second["other_attempt_id"] == ids[0],
              f"{first['other_attempt_id']} / {second['other_attempt_id']}")
        check("renaming identifiers did not hide it",
              first["similarity"] >= 0.8, str(first["similarity"]))

    # The third wrote something genuinely different and must not be caught
    # up in it. A false match is an accusation.
    check("the independent submission is not matched",
          by_id[ids[2]]["similarity"] is None, str(by_id[ids[2]]["similarity"]))

    check("the match raises the integrity score",
          by_id[ids[0]]["integrity"]["score"] > 0, str(by_id[ids[0]]["integrity"]))
    check("and leaves the independent one alone",
          by_id[ids[2]]["integrity"]["score"] == 0, str(by_id[ids[2]]["integrity"]))


def test_an_unfiltered_panel_says_it_did_not_compare():
    print("\nNo assessment chosen")
    _, employer, _, _ = _seed_cohort([SOLUTION, COPY])
    rows = asyncio.run(comms.list_candidates(None, employer))
    # Comparing an answer to one problem against an answer to a different
    # problem is meaningless, so an unfiltered panel compares nothing --
    # and has to say so rather than render a column of blanks that read as
    # clean results.
    check("nothing was compared", all(r["compared"] is False for r in rows), str(rows[:1]))
    check("and no match is claimed",
          all(r["similarity"] is None for r in rows), str(rows[:1]))


def test_the_assistant_excuses_the_match_through_the_panel():
    print("\nBoth had the assistant")
    ids, employer, _, assessment_id = _seed_cohort(
        [SOLUTION, COPY, OTHER], allow_ai=True
    )
    rows = {r["attempt_id"]: r for r in asyncio.run(
        comms.list_candidates(assessment_id, employer))}

    match = rows[ids[0]]["similarity"]
    check("the match is still shown", match is not None, str(match))
    if match:
        check("marked as explained by the assistant",
              match["assistant_explains"] is True, str(match))
        check("and not notable", match["notable"] is False, str(match))
    # The point: an agent gives two candidates the same answer without
    # them meeting. Scoring that would punish them for using a tool the
    # assessment told them they could use.
    check("so the integrity score is untouched",
          rows[ids[0]]["integrity"]["score"] == 0, str(rows[ids[0]]["integrity"]))


def test_the_drawer_lists_every_match_for_one_attempt():
    print("\nThe drawer")
    ids, employer, _, _ = _seed_cohort([SOLUTION, COPY, OTHER])
    detail = asyncio.run(comms.candidate_detail(ids[0], employer))

    check("similarity travels with the detail", "similarity" in detail, str(sorted(detail)))
    sim_block = detail.get("similarity") or {}
    check("the comparison ran", sim_block.get("compared") is True, str(sim_block))
    matches = sim_block.get("matches") or []
    check("the match is listed", len(matches) == 1, str(matches))
    if matches:
        check("naming the other attempt",
              matches[0]["other_attempt_id"] == ids[1], str(matches[0]))
        check("and the question it was on",
              matches[0]["question_id"] == "q1", str(matches[0]))

    clean = asyncio.run(comms.candidate_detail(ids[2], employer))
    check("an uninvolved attempt was compared and had nothing",
          (clean["similarity"]["compared"], clean["similarity"]["matches"]) == (True, []),
          str(clean["similarity"]))


def test_starter_code_is_subtracted_through_the_route():
    print("\nThe employer's own skeleton")
    # Every submission opens with the starter the employer wrote. If the
    # route fails to pass it through, these three become a match and the
    # employer who scaffolded most sees the most collusion.
    ids, employer, _, assessment_id = _seed_cohort([
        LRU_STARTER + "\n" + OTHER,
        LRU_STARTER + "\n" + SOLUTION.replace("store", "box").replace("order", "seq"),
        LRU_STARTER + "\n        return 0\n",
    ])
    rows = {r["attempt_id"]: r for r in asyncio.run(
        comms.list_candidates(assessment_id, employer))}
    check("sharing only the starter is not a match",
          all(rows[i]["similarity"] is None for i in ids),
          str({i: rows[i]["similarity"] for i in ids}))


def test_a_match_never_names_another_orgs_attempt():
    print("\nCohort boundaries")
    # Two orgs, same code, same assessment id. The id cannot collide in
    # practice, but a match names another attempt by id, so a leak here
    # would be a leak through the one feature built to point at other
    # people's submissions.
    shared_assessment = f"ass-shared-{uuid.uuid4().hex[:8]}"
    mine, employer, my_org, _ = _seed_cohort(
        [SOLUTION, COPY], assessment_id=shared_assessment
    )
    theirs, _, _, _ = _seed_cohort(
        [SOLUTION, COPY], org=f"org-other-{uuid.uuid4().hex[:6]}",
        assessment_id=shared_assessment,
    )

    rows = asyncio.run(comms.list_candidates(shared_assessment, employer))
    listed = {r["attempt_id"] for r in rows}
    check("the other org's attempts are not listed",
          listed.isdisjoint(theirs), str(listed & set(theirs)))
    named = {
        r["similarity"]["other_attempt_id"] for r in rows if r["similarity"]
    }
    check("and are never named in a match",
          named.isdisjoint(theirs), str(named & set(theirs)))

    detail = asyncio.run(comms.candidate_detail(mine[0], employer))
    drawer_named = {m["other_attempt_id"] for m in detail["similarity"]["matches"]}
    check("the drawer does not name them either",
          drawer_named.isdisjoint(theirs), str(drawer_named & set(theirs)))


def test_a_cohort_of_one_is_not_a_comparison():
    print("\nNobody to compare against")
    _, employer, _, assessment_id = _seed_cohort([SOLUTION])
    rows = asyncio.run(comms.list_candidates(assessment_id, employer))
    # One submission cannot match anything. "Compared and found nothing"
    # and "there was nobody to compare against" are different answers and
    # the panel must not render the second as the first.
    check("no comparison is claimed",
          all(r["compared"] is False for r in rows), str(rows))
    check("and the integrity score is untouched",
          rows[0]["integrity"]["score"] == 0, str(rows[0]["integrity"]))

def main():
    print("=" * 70)
    print("RECRUITER ROUTES")
    print("=" * 70)
    test_a_verdict_can_be_changed()
    test_a_decision_needs_an_attempt_in_your_org()
    test_the_panel_reads_what_the_route_wrote()
    test_another_orgs_attempt_is_not_readable()

    test_the_panel_surfaces_a_copied_submission()
    test_an_unfiltered_panel_says_it_did_not_compare()
    test_the_assistant_excuses_the_match_through_the_panel()
    test_the_drawer_lists_every_match_for_one_attempt()
    test_starter_code_is_subtracted_through_the_route()
    test_a_match_never_names_another_orgs_attempt()
    test_a_cohort_of_one_is_not_a_comparison()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
