"""
Blind review: judge the work before you know whose it is.
Location: backend/tests/test_blind_review.py

Run: python tests/test_blind_review.py

Why
---
A name carries a gender, an ethnicity, a university and sometimes an age, and
all four move a reviewer's reading of the same submission. The panel showed
the username at the top of every row.

The properties worth protecting
-------------------------------
**The name is gone from the RESPONSE.** Not blurred in the client. A
client-side mask is defeated by devtools and, worse, gives an honest reviewer
confidence in a protection that is not there. Every assertion below reads the
payload, because that is where the protection either is or is not.

**One rule, not two.** The blind lifts exactly when this reviewer has filed
their own review -- the same condition that releases other people's reviews.
You form your judgement first, then you learn who it was and what everyone
else thought.

**It lifts per reviewer, not per attempt.** Ann filing hers must not reveal
the name to Bob, who has not.

**The pseudonym is stable.** Two reviewers talking about "Candidate 7A3F2B"
mean the same person, a reload does not rename anybody, and a new submission
does not shuffle the others.

**The drawer is blinded too.** That is where a reviewer spends their
attention, so a panel that blinds the table and not the drawer has blinded
nothing.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from db import get_repository  # noqa: E402
from models.platform_schemas import PublicUser, RecruiterVerdict, ReviewRequest  # noqa: E402
from services.comms_service import blinding  # noqa: E402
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


# =============================================================================
# The pure module
# =============================================================================

def test_the_pseudonym_is_stable_and_distinct():
    first = blinding.pseudonym("att-1")
    check("the same attempt always gets the same name",
          first == blinding.pseudonym("att-1"), first)
    check("a different attempt gets a different one",
          first != blinding.pseudonym("att-2"),
          f"{first} vs {blinding.pseudonym('att-2')}")
    check("it says what it is", first.startswith("Candidate "), first)
    # The literal, not the constant. Asserting against PSEUDONYM_DIGITS is
    # self-fulfilling: the number could be dropped to 3 and the test would
    # still pass, and 3 hex digits is 4,096 names -- which collides inside a
    # cohort of a hundred about seven times in ten.
    check("and carries six digits, so a collision is not a thing that happens",
          len(first.split(" ")[1]) == 6, first)
    check("a hundred attempts produce a hundred distinct names",
          len({blinding.pseudonym(f"att-{i}") for i in range(100)}) == 100)
    # A counter would renumber everybody the moment the panel is sorted
    # differently, and a reviewer's note saying "Candidate 3 was strong"
    # would be wrong by the afternoon.
    check("it is derived from the id, not a position",
          blinding.pseudonym("att-9") == blinding.pseudonym("att-9"))


def test_a_missing_id_does_not_share_a_name():
    # An attempt with no id is a bug upstream. Giving every broken row the
    # same pseudonym would make two different people look like one.
    check("a missing id still produces a name",
          blinding.pseudonym(None).startswith("Candidate"))
    check("and it is not a real-looking one",
          blinding.pseudonym(None) != blinding.pseudonym("att-1"))


def test_blind_required_reads_the_assessment():
    check("an assessment that asks for it is blind",
          blinding.blind_required({"blind_review": True}) is True)
    check("one that does not is not",
          blinding.blind_required({"blind_review": False}) is False)
    check("and neither is one that never heard of it",
          blinding.blind_required({}) is False)
    check("a missing assessment does not crash the panel",
          blinding.blind_required(None) is False)


def test_a_row_is_masked_only_when_it_should_be():
    row = {"attempt_id": "att-1", "candidate_username": "dana"}

    masked = blinding.apply_to_row(row, blind=True, reviewed=False)
    check("the name is replaced", masked["candidate_username"] != "dana",
          masked["candidate_username"])
    check("with the stable pseudonym",
          masked["candidate_username"] == blinding.pseudonym("att-1"),
          masked["candidate_username"])
    # A pseudonym with no explanation reads as a bug, or worse as a candidate
    # who declined to give their name.
    check("and the row says why", masked["blinded"] is True, str(masked))

    check("a reviewer who has filed sees the name",
          blinding.apply_to_row(row, blind=True, reviewed=True)["candidate_username"]
          == "dana")
    check("an assessment that is not blind shows the name",
          blinding.apply_to_row(row, blind=False, reviewed=False)["candidate_username"]
          == "dana")
    check("and says it is not blinded",
          blinding.apply_to_row(row, blind=False, reviewed=False)["blinded"] is False)


def test_masking_does_not_mutate_the_row_it_was_given():
    row = {"attempt_id": "att-1", "candidate_username": "dana"}
    blinding.apply_to_row(row, blind=True, reviewed=False)
    check("the caller's row is untouched", row["candidate_username"] == "dana",
          str(row))


def test_reviewed_by_is_per_reviewer():
    reviews = [{"reviewer_id": "ann"}, {"reviewer_id": "bob"}]
    check("a reviewer who filed is recognised", blinding.reviewed_by(reviews, "ann"))
    check("one who has not is not", blinding.reviewed_by(reviews, "cat") is False)
    check("and neither is nobody", blinding.reviewed_by(reviews, None) is False)


# =============================================================================
# Through the real routes
# =============================================================================

def _seed(*, blind=True):
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    attempt_id = f"att-{suffix}"
    assessment_id = f"ass-{suffix}"

    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [{"id": "s1", "title": "Coding", "questions": [
            {"id": "q1", "type": "coding", "prompt": "Two sum."},
        ]}],
        "permissions": {}, "blind_review": blind,
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
        "assignment_id": f"asg-{suffix}", "candidate_username": "dana-the-candidate",
        "status": "submitted", "overall_score": 72, "answers": [],
        "proctoring_summary": {}, "submitted_at": "2026-02-01T00:00:00Z",
    }))

    def employer(tag):
        return PublicUser(
            id=f"{tag}-{suffix}", username=f"{tag}-{suffix}",
            email=f"{tag}{suffix}@example.com", role="employer_admin", org_id=org,
        )

    return attempt_id, employer("ann"), employer("bob")


def _file(attempt_id, user, verdict="advance"):
    return asyncio.run(
        comms.record_review(
            ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict(verdict)),
            user,
        )
    )


def _row(attempt_id, user):
    rows = asyncio.run(comms.list_candidates(user=user))
    return next(r for r in rows if r["attempt_id"] == attempt_id)


def test_the_panel_hides_the_name_in_the_payload():
    attempt_id, ann, _ = _seed()
    row = _row(attempt_id, ann)
    # Read the payload, not the screen: a client-side mask is defeated by
    # devtools and gives an honest reviewer confidence in nothing.
    check("the real name is not in the response",
          "dana-the-candidate" not in str(row), str(row)[:160])
    check("a pseudonym stands in its place",
          row["candidate_username"] == blinding.pseudonym(attempt_id),
          row["candidate_username"])
    check("and the row says it is blinded", row["blinded"] is True, str(row["blinded"]))


def test_filing_your_review_lifts_the_blind():
    attempt_id, ann, _ = _seed()
    check("blinded before", _row(attempt_id, ann)["blinded"] is True)
    _file(attempt_id, ann)
    after = _row(attempt_id, ann)
    check("the name appears once you have filed",
          after["candidate_username"] == "dana-the-candidate",
          after["candidate_username"])
    check("and the row says it is no longer blinded", after["blinded"] is False)


def test_the_blind_lifts_per_reviewer_not_per_attempt():
    attempt_id, ann, bob = _seed()
    _file(attempt_id, ann)
    # The whole point. If Ann filing hers revealed the name to Bob, the first
    # reviewer to look would unblind the attempt for the entire panel.
    check("ann sees the name", _row(attempt_id, ann)["blinded"] is False)
    check("bob still does not", _row(attempt_id, bob)["blinded"] is True)
    check("and bob's payload does not carry it",
          "dana-the-candidate" not in str(_row(attempt_id, bob)))


def test_an_assessment_that_does_not_ask_shows_the_name():
    attempt_id, ann, _ = _seed(blind=False)
    row = _row(attempt_id, ann)
    check("the name is shown", row["candidate_username"] == "dana-the-candidate",
          row["candidate_username"])
    check("and the row says it is not blinded", row["blinded"] is False)


def test_the_drawer_is_blinded_too():
    attempt_id, ann, _ = _seed()
    detail = asyncio.run(comms.candidate_detail(attempt_id, user=ann))
    # The drawer is where a reviewer spends their attention. Blinding the
    # table and not the drawer would be blinding nothing.
    check("the drawer's attempt carries the pseudonym",
          detail["attempt"]["candidate_username"] == blinding.pseudonym(attempt_id),
          detail["attempt"]["candidate_username"])
    check("the drawer says it is blinded", detail["blinded"] is True)

    _file(attempt_id, ann)
    after = asyncio.run(comms.candidate_detail(attempt_id, user=ann))
    check("and lifts on the same condition",
          after["attempt"]["candidate_username"] == "dana-the-candidate",
          after["attempt"]["candidate_username"])
    check("and says so", after["blinded"] is False)


def test_blinding_does_not_touch_the_stored_attempt():
    # The replacement happens on the way out. An employer who turns blind
    # review off must get their candidates' names back, not a bank of
    # pseudonyms somebody wrote over the rows.
    attempt_id, ann, _ = _seed()
    _ = _row(attempt_id, ann)
    stored = asyncio.run(get_repository().get("attempts", attempt_id))
    check("the attempt still holds the real name",
          stored["candidate_username"] == "dana-the-candidate",
          stored["candidate_username"])


if __name__ == "__main__":
    print("=" * 62)
    print("BLIND REVIEW -- judge the work before you know whose it is")
    print("=" * 62)

    test_the_pseudonym_is_stable_and_distinct()
    test_a_missing_id_does_not_share_a_name()
    test_blind_required_reads_the_assessment()
    test_a_row_is_masked_only_when_it_should_be()
    test_masking_does_not_mutate_the_row_it_was_given()
    test_reviewed_by_is_per_reviewer()

    test_the_panel_hides_the_name_in_the_payload()
    test_filing_your_review_lifts_the_blind()
    test_the_blind_lifts_per_reviewer_not_per_attempt()
    test_an_assessment_that_does_not_ask_shows_the_name()
    test_the_drawer_is_blinded_too()
    test_blinding_does_not_touch_the_stored_attempt()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
