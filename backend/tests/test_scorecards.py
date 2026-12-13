"""
Structured reviews: several opinions on one candidate, kept apart.
Location: backend/tests/test_scorecards.py

Run: python tests/test_scorecards.py

The defect behind this file
---------------------------
A decision row's id IS the attempt id, and it is upserted. Two recruiters
reviewing the same candidate silently overwrote each other -- the second
verdict replaced the first, `decided_by` went with it, and nothing recorded
that a first opinion had ever existed. The panel showed one verdict and gave
a reader no way to tell one decision from three arguments.

The properties worth protecting
-------------------------------
**Nobody's opinion is overwritten.** Two reviewers produce two rows. Filing
your own cannot touch anybody else's, and revisiting your own edits it
rather than adding a second.

**Independence is enforced, not requested.** A reviewer cannot read anybody
else's review until they have filed their own. Reading "strong hire" before
you write yours changes what you write, reliably, and nobody who does it
notices that it did. The count is still honest while the content is withheld.

**One review is not a consensus.** A single review reports `single`, never
`unanimous`. Agreement between one person and nobody is not agreement.

**Verdicts are never averaged.** Two advances and a reject is reported as
two advances and a reject.

**An unrated criterion is unrated.** Not a middle value, not dropped: the
summary says how many reviewers left it blank, so a criterion two people
skipped cannot read as agreement between the rest.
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
from models.platform_schemas import PublicUser, RecruiterVerdict, ReviewRequest  # noqa: E402
from services.comms_service import routes as comms  # noqa: E402
from services.comms_service import scorecards as sc  # noqa: E402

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


def review(reviewer, verdict, ratings=None):
    return {
        "reviewer_id": reviewer,
        "reviewer_username": reviewer,
        "verdict": verdict,
        "ratings": ratings or {},
    }


# =============================================================================
# The pure module
# =============================================================================

def test_the_scorecard_has_no_middle():
    # An even scale has no "fine either way", which is the rating people
    # reach for when they have not decided and which tells a later reader
    # nothing at all.
    check("the scale runs 1 to 4", (sc.MIN_RATING, sc.MAX_RATING) == (1, 4),
          f"{sc.MIN_RATING}-{sc.MAX_RATING}")
    check("every point has a meaning", set(sc.RATING_LABELS) == {1, 2, 3, 4},
          str(sc.RATING_LABELS))
    check("there is no neutral label",
          not any("neutral" in v.lower() or "maybe" in v.lower()
                  for v in sc.RATING_LABELS.values()), str(sc.RATING_LABELS))


def test_an_assessment_may_name_its_own_criteria():
    check("no criteria means the built-in set",
          sc.criteria_for({"id": "a"}) == sc.DEFAULT_CRITERIA)
    check("an empty list means the built-in set",
          sc.criteria_for({"scorecard_criteria": []}) == sc.DEFAULT_CRITERIA)
    check("a list of blanks means the built-in set",
          sc.criteria_for({"scorecard_criteria": ["", "   "]}) == sc.DEFAULT_CRITERIA)
    check("named criteria are used",
          sc.criteria_for({"scorecard_criteria": ["SQL", "Debugging"]}) == ["SQL", "Debugging"])
    check("a missing assessment does not crash the scorecard",
          sc.criteria_for(None) == sc.DEFAULT_CRITERIA)


def test_ratings_outside_the_scorecard_are_dropped():
    criteria = ["Problem solving", "Role fit"]
    cleaned = sc.clean_ratings(
        {
            "Problem solving": 3,
            "Role fit": 9,            # off the scale
            "Vibes": 4,               # not on this scorecard
            "Code quality": 2,        # not on this scorecard
        },
        criteria,
    )
    check("a rating against an unknown criterion is dropped",
          "Vibes" not in cleaned and "Code quality" not in cleaned, str(cleaned))
    check("a rating off the scale is dropped", "Role fit" not in cleaned, str(cleaned))
    check("a valid rating survives", cleaned == {"Problem solving": 3}, str(cleaned))


def test_a_boolean_is_not_a_rating():
    # True is an int in Python and would store as a 1 -- a strong no filed by
    # a type error.
    check("a boolean rating is dropped",
          sc.clean_ratings({"Role fit": True}, ["Role fit"]) == {})


def test_one_review_is_not_a_consensus():
    summary = sc.summarise([review("a", "advance")], sc.DEFAULT_CRITERIA)
    check("a single review says single", summary["agreement"] == "single",
          summary["agreement"])
    check("and is not called unanimous", summary["agreement"] != "unanimous")
    check("no reviews says none",
          sc.summarise([], sc.DEFAULT_CRITERIA)["agreement"] == "none")


def test_verdicts_are_counted_not_averaged():
    summary = sc.summarise(
        [review("a", "advance"), review("b", "advance"), review("c", "reject")],
        sc.DEFAULT_CRITERIA,
    )
    check("each verdict is counted",
          summary["verdicts"] == {"advance": 2, "reject": 1}, str(summary["verdicts"]))
    check("disagreement is reported as a split", summary["agreement"] == "split",
          summary["agreement"])
    check("no average verdict is produced",
          "average" not in summary and "mean" not in summary, str(summary.keys()))


def test_agreement_distinguishes_a_split_from_a_lean():
    unanimous = sc.summarise([review("a", "advance"), review("b", "advance")],
                             sc.DEFAULT_CRITERIA)
    leaning = sc.summarise([review("a", "advance"), review("b", "schedule_live")],
                           sc.DEFAULT_CRITERIA)
    split = sc.summarise([review("a", "advance"), review("b", "reject")],
                         sc.DEFAULT_CRITERIA)
    both_reject = sc.summarise([review("a", "reject"), review("b", "reject")],
                               sc.DEFAULT_CRITERIA)
    check("identical verdicts are unanimous", unanimous["agreement"] == "unanimous",
          unanimous["agreement"])
    # Both want to go forward and differ on the next step. A real difference,
    # but not the one a reviewer opening this panel is worried about.
    check("agreeing on the direction is a lean, not a split",
          leaning["agreement"] == "leaning", leaning["agreement"])
    check("opposite directions is a split", split["agreement"] == "split",
          split["agreement"])
    check("two rejections are unanimous", both_reject["agreement"] == "unanimous",
          both_reject["agreement"])


def test_an_unrated_criterion_is_reported_as_unrated():
    summary = sc.summarise(
        [
            review("a", "advance", {"Problem solving": 4}),
            review("b", "advance", {}),
            review("c", "reject", {"Problem solving": 2}),
        ],
        ["Problem solving", "Role fit"],
    )
    by_name = {c["name"]: c for c in summary["criteria"]}
    check("the ratings that exist are kept, in order",
          by_name["Problem solving"]["ratings"] == [2, 4],
          str(by_name["Problem solving"]))
    check("the reviewer who skipped it is counted",
          by_name["Problem solving"]["unrated"] == 1, str(by_name["Problem solving"]))
    check("a criterion nobody rated is not silently absent",
          by_name["Role fit"]["ratings"] == [] and by_name["Role fit"]["unrated"] == 3,
          str(by_name["Role fit"]))
    check("an unrated criterion has no low or high",
          by_name["Role fit"]["low"] is None and by_name["Role fit"]["high"] is None,
          str(by_name["Role fit"]))


def test_a_criterion_reviewers_disagree_about_says_so():
    criteria = ["Problem solving"]
    disputed = sc.summarise(
        [review("a", "advance", {"Problem solving": 4}),
         review("b", "reject", {"Problem solving": 1})],
        criteria,
    )["criteria"][0]
    agreed = sc.summarise(
        [review("a", "advance", {"Problem solving": 4}),
         review("b", "advance", {"Problem solving": 3})],
        criteria,
    )["criteria"][0]
    check("opposite sides of the scale is a dispute", disputed["disputed"] is True,
          str(disputed))
    check("and the spread is on screen rather than a mean",
          (disputed["low"], disputed["high"]) == (1, 4), str(disputed))
    check("both on the same side is not a dispute", agreed["disputed"] is False,
          str(agreed))


def test_a_review_with_no_verdict_is_not_counted():
    # Defence in depth: the route refuses `pending`, and the summary would
    # not count one even if a row got in another way.
    summary = sc.summarise([review("a", "pending"), review("b", "advance")],
                           sc.DEFAULT_CRITERIA)
    check("a verdictless row is not in the verdict counts",
          summary["verdicts"] == {"advance": 1}, str(summary["verdicts"]))


# =============================================================================
# Independence
# =============================================================================

def test_others_are_withheld_until_you_file_your_own():
    reviews = [review("ann", "advance"), review("bob", "reject")]

    before = sc.visible_to(reviews, "cat")
    check("a reviewer who has not filed sees no others", before["others"] == [],
          str(before["others"]))
    check("but is told how many exist", before["others_count"] == 2, str(before))
    check("and is told they are being withheld", before["withheld"] is True, str(before))
    check("and has no review of their own yet", before["mine"] is None, str(before))

    after = sc.visible_to(reviews + [review("cat", "advance")], "cat")
    check("filing your own unlocks the others", len(after["others"]) == 2,
          str(after["others"]))
    check("and nothing is withheld any more", after["withheld"] is False, str(after))
    check("your own is handed back separately",
          after["mine"]["reviewer_id"] == "cat", str(after["mine"]))


def test_the_first_reviewer_is_not_told_something_is_hidden():
    # Nothing is being withheld from the first person to look. Saying it is
    # would imply an opinion exists that they are not being shown.
    alone = sc.visible_to([], "ann")
    check("an unreviewed attempt withholds nothing", alone["withheld"] is False,
          str(alone))
    check("and says so with a count of zero", alone["others_count"] == 0, str(alone))


# =============================================================================
# Through the real routes
# =============================================================================

def _seed(*, criteria=None):
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    attempt_id = f"att-{suffix}"
    assessment_id = f"ass-{suffix}"

    assessment = {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [{"id": "s1", "title": "Coding", "questions": [
            {"id": "q1", "type": "coding", "prompt": "Two sum."},
        ]}],
        "permissions": {},
    }
    if criteria is not None:
        assessment["scorecard_criteria"] = criteria
    asyncio.run(repo.insert("assessments", assessment))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
        "assignment_id": f"asg-{suffix}", "candidate_username": f"dana-{suffix}",
        "status": "submitted", "overall_score": 72, "answers": [],
        "proctoring_summary": {}, "submitted_at": "2026-02-01T00:00:00Z",
    }))

    def employer(tag):
        return PublicUser(
            id=f"{tag}-{suffix}", username=f"{tag}-{suffix}",
            email=f"{tag}{suffix}@example.com", role="employer_admin", org_id=org,
        )

    return attempt_id, employer("ann"), employer("bob"), org


def _file(attempt_id, user, verdict, ratings=None, note=None):
    return asyncio.run(
        comms.record_review(
            ReviewRequest(
                attempt_id=attempt_id,
                verdict=RecruiterVerdict(verdict),
                ratings=ratings or {},
                note=note,
            ),
            user,
        )
    )


def test_two_reviewers_do_not_overwrite_each_other():
    attempt_id, ann, bob, _ = _seed()
    _file(attempt_id, ann, "advance", {"Role fit": 4})
    result = _file(attempt_id, bob, "reject", {"Role fit": 1})

    check("both reviews exist", result["summary"]["count"] == 2, str(result["summary"]))
    check("and both verdicts are kept",
          result["summary"]["verdicts"] == {"advance": 1, "reject": 1},
          str(result["summary"]["verdicts"]))
    check("the disagreement is reported", result["summary"]["agreement"] == "split",
          result["summary"]["agreement"])


def test_revisiting_your_own_edits_it():
    attempt_id, ann, _, _ = _seed()
    _file(attempt_id, ann, "advance")
    again = _file(attempt_id, ann, "reject", note="changed my mind")

    check("a second filing does not add a second review",
          again["summary"]["count"] == 1, str(again["summary"]))
    check("the verdict is the newer one", again["review"]["verdict"] == "reject",
          str(again["review"]))
    check("and the note came with it", again["review"]["note"] == "changed my mind",
          str(again["review"]))


def test_the_route_refuses_a_review_with_no_opinion():
    attempt_id, ann, _, _ = _seed()
    try:
        _file(attempt_id, ann, "pending")
        check("a pending review is refused", False, "no error raised")
    except HTTPException as exc:
        check("a pending review is refused", exc.status_code == 400,
              f"{exc.status_code}: {exc.detail}")


def test_the_route_refuses_another_org():
    attempt_id, _, _, _ = _seed()
    outsider = PublicUser(
        id="x", username="x", email="x@example.com",
        role="employer_admin", org_id="some-other-org",
    )
    try:
        _file(attempt_id, outsider, "advance")
        check("a reviewer from another org is refused", False, "no error raised")
    except HTTPException as exc:
        check("a reviewer from another org is refused", exc.status_code == 404,
              f"{exc.status_code}: {exc.detail}")


def test_the_drawer_withholds_until_you_have_filed():
    attempt_id, ann, bob, _ = _seed()
    _file(attempt_id, ann, "advance", {"Role fit": 4}, note="strong on fundamentals")

    before = asyncio.run(comms.candidate_detail(attempt_id, user=bob))["review"]
    check("bob cannot read ann's review", before["others"] == [], str(before["others"]))
    check("but is told one exists", before["others_count"] == 1, str(before))
    check("and that it is being withheld", before["withheld"] is True, str(before))
    # The summary is the same information in aggregate -- withholding the
    # text and handing over the tally would be a hole in the same wall.
    check("and gets no summary either", before["summary"] is None, str(before))
    check("the scorecard's criteria come with it",
          before["criteria"] == sc.DEFAULT_CRITERIA, str(before["criteria"]))

    _file(attempt_id, bob, "reject")
    after = asyncio.run(comms.candidate_detail(attempt_id, user=bob))["review"]
    check("filing unlocks ann's review", len(after["others"]) == 1, str(after["others"]))
    check("including her note",
          after["others"][0]["note"] == "strong on fundamentals", str(after["others"][0]))
    check("and the summary appears", after["summary"]["count"] == 2, str(after["summary"]))


def test_the_panel_shows_how_many_and_whether_they_agree():
    attempt_id, ann, bob, _ = _seed()
    _file(attempt_id, ann, "advance")
    _file(attempt_id, bob, "advance")

    rows = asyncio.run(comms.list_candidates(user=ann))
    row = next(r for r in rows if r["attempt_id"] == attempt_id)
    check("the row carries a review summary", "review" in row, str(row.keys()))
    check("with the count", row["review"]["count"] == 2, str(row["review"]))
    check("and the agreement", row["review"]["agreement"] == "unanimous",
          str(row["review"]))


def test_an_unreviewed_attempt_reads_as_unreviewed():
    attempt_id, ann, _, _ = _seed()
    rows = asyncio.run(comms.list_candidates(user=ann))
    row = next(r for r in rows if r["attempt_id"] == attempt_id)
    check("no reviews is none, not disagreement",
          row["review"]["agreement"] == "none", str(row["review"]))
    check("and the count is zero", row["review"]["count"] == 0, str(row["review"]))


def test_the_assessments_own_criteria_reach_the_reviewer():
    attempt_id, ann, _, _ = _seed(criteria=["SQL", "Debugging"])
    result = _file(attempt_id, ann, "advance", {"SQL": 4, "Role fit": 4})
    check("the assessment's criteria are used",
          result["criteria"] == ["SQL", "Debugging"], str(result["criteria"]))
    check("a rating against a criterion it does not ask about is dropped",
          result["review"]["ratings"] == {"SQL": 4}, str(result["review"]["ratings"]))


def test_the_final_decision_records_who_and_when():
    attempt_id, ann, _, _ = _seed()
    from models.platform_schemas import DecisionRequest

    result = asyncio.run(
        comms.record_decision(
            DecisionRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.ADVANCE),
            ann,
        )
    )
    decision = result["decision"]
    check("the decision names who made it", decision["decided_by"] == ann.id,
          str(decision))
    check("by name as well as id",
          decision["decided_by_username"] == ann.username, str(decision))
    check("and when", bool(decision.get("decided_at")), str(decision))


def test_a_decision_does_not_erase_the_reviews():
    # The decision is still singular and still replaces the last one. What
    # changed is that the individual opinions are no longer the thing being
    # replaced.
    attempt_id, ann, bob, _ = _seed()
    _file(attempt_id, ann, "advance")
    _file(attempt_id, bob, "reject")

    from models.platform_schemas import DecisionRequest
    asyncio.run(
        comms.record_decision(
            DecisionRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.REJECT),
            bob,
        )
    )
    detail = asyncio.run(comms.candidate_detail(attempt_id, user=bob))
    check("both reviews survive the decision", detail["review"]["summary"]["count"] == 2,
          str(detail["review"]["summary"]))
    check("including the one that disagreed with it",
          detail["review"]["summary"]["verdicts"].get("advance") == 1,
          str(detail["review"]["summary"]["verdicts"]))


if __name__ == "__main__":
    print("=" * 62)
    print("SCORECARDS -- several opinions on one candidate, kept apart")
    print("=" * 62)

    test_the_scorecard_has_no_middle()
    test_an_assessment_may_name_its_own_criteria()
    test_ratings_outside_the_scorecard_are_dropped()
    test_a_boolean_is_not_a_rating()
    test_one_review_is_not_a_consensus()
    test_verdicts_are_counted_not_averaged()
    test_agreement_distinguishes_a_split_from_a_lean()
    test_an_unrated_criterion_is_reported_as_unrated()
    test_a_criterion_reviewers_disagree_about_says_so()
    test_a_review_with_no_verdict_is_not_counted()

    test_others_are_withheld_until_you_file_your_own()
    test_the_first_reviewer_is_not_told_something_is_hidden()

    test_two_reviewers_do_not_overwrite_each_other()
    test_revisiting_your_own_edits_it()
    test_the_route_refuses_a_review_with_no_opinion()
    test_the_route_refuses_another_org()
    test_the_drawer_withholds_until_you_have_filed()
    test_the_panel_shows_how_many_and_whether_they_agree()
    test_an_unreviewed_attempt_reads_as_unreviewed()
    test_the_assessments_own_criteria_reach_the_reviewer()
    test_the_final_decision_records_who_and_when()
    test_a_decision_does_not_erase_the_reviews()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
