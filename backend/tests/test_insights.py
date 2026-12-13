"""
Org-level analytics: the funnel, outcomes, scores, integrity and defence.
Location: backend/tests/test_insights.py

Run: python tests/test_insights.py

Why this file exists
--------------------
Everything this product measures was readable one candidate at a time and
nowhere in aggregate. The page that looks like it answers this -- /progress --
reads the candidate's own practice sessions out of their browser and has
never had anything to do with an employer.

Aggregates are where misleading numbers come from, because a summary hides
the rows it was computed over. So most of what is asserted below is the
refusal to report.

The five properties worth protecting
------------------------------------
**Nobody-was-watching is not clean.** An attempt at an assessment with no
proctoring switched on cannot produce a proctoring event. Filing it under
"no flags" is the most misleading thing this page could do, and it is what
the candidate panel used to do before the weighting was written.

**Never-asked is not refused.** A classic screen does not ask for a defence.
Counting its attempts as unanswered defences would turn every unaided
assessment in the org into a candidate who would not explain themselves.

**Unscored is not zero.** An attempt whose scoring failed has no score. It is
reported as unscored rather than dragging the median down.

**No invented pass mark.** Nothing in this product defines a passing score.
The advance rate is a count of decisions somebody actually made, over the
people they actually looked at, and it is None when nobody has been.

**One restless candidate is not forty incidents.** The signal breakdown counts
attempts in which a signal fired, not events.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from db import get_repository  # noqa: E402
from models.platform_schemas import PublicUser  # noqa: E402
from services.comms_service import insights  # noqa: E402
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


WATCHED = {"require_camera": True, "block_tab_switch": True, "force_fullscreen": True}
DEFENDED = {"require_code_defence": True}


def attempt(aid="att", *, assessment="a1", score=72.0, submitted=True,
            events=None, expired=False, defence=None, status=None):
    return {
        "id": aid,
        "assessment_id": assessment,
        "assignment_id": f"asg-{aid}",
        "status": status or ("submitted" if submitted else "started"),
        "overall_score": score,
        "submitted_at": "2026-02-01T00:00:00Z" if submitted else None,
        "proctoring_summary": events or {},
        "expired": expired,
        "defence": defence,
    }


def build(attempts, *, assignments=1, permissions=None, decisions=None):
    return insights.build(
        assignments=[{"id": f"asg{i}"} for i in range(assignments)],
        attempts=attempts,
        assessments={"a1": {"id": "a1", "title": "Screen",
                            "permissions": permissions or {}}},
        decisions=decisions or {},
    )


# =============================================================================
# The funnel
# =============================================================================

def test_the_funnel_counts_each_stage():
    report = build(
        [attempt("a"), attempt("b"), attempt("c", submitted=False)],
        assignments=5,
        decisions={"a": {"verdict": "advance"}},
    )
    t = report["totals"]
    check("invitations are counted", t["invited"] == 5, str(t))
    check("every attempt counts as started", t["started"] == 3, str(t))
    check("only finished attempts count as submitted", t["submitted"] == 2, str(t))
    check("only real verdicts count as reviewed", t["reviewed"] == 1, str(t))


def test_a_pending_verdict_is_not_a_review():
    report = build([attempt("a")], decisions={"a": {"verdict": "pending"}})
    check("an explicitly pending attempt is not reviewed",
          report["totals"]["reviewed"] == 0, str(report["totals"]))


def test_an_expired_attempt_still_submitted():
    # The sweep closes it, the autosave is scored, and a funnel that dropped
    # these would hide the people most worth looking at.
    report = build([attempt("a", expired=True, status="evaluated")])
    check("an expired attempt counts as submitted",
          report["totals"]["submitted"] == 1, str(report["totals"]))
    check("and is reported separately as expired",
          report["totals"]["expired"] == 1, str(report["totals"]))


def test_a_timestamp_is_enough_on_its_own():
    # The two halves of the submitted test are deliberately independent. A
    # status value added later -- "scored", say -- must not silently drop
    # every attempt carrying it out of the funnel.
    odd = attempt("a", submitted=False, status="something_new")
    odd["submitted_at"] = "2026-02-01T00:00:00Z"
    report = build([odd])
    check("an attempt with a submitted_at counts however its status reads",
          report["totals"]["submitted"] == 1, str(report["totals"]))


def test_an_attempt_closed_by_the_sweep_counts():
    # Status "evaluated" with no submitted_at: the sweep's own shape.
    closed = attempt("a", submitted=False, status="evaluated")
    report = build([closed])
    check("a swept attempt is submitted even with no submitted_at",
          report["totals"]["submitted"] == 1, str(report["totals"]))


# =============================================================================
# Outcomes
# =============================================================================

def test_the_backlog_is_the_whole_backlog():
    report = build(
        [attempt("a"), attempt("b"), attempt("c")],
        decisions={"a": {"verdict": "advance"}, "b": {"verdict": "pending"}},
    )
    o = report["outcomes"]
    # b was explicitly left pending and c was never opened. From a reviewer's
    # side those are the same queue, and splitting them makes it look shorter.
    check("undecided and explicitly pending are one queue", o["pending"] == 2, str(o))
    check("decisions are counted", o["decided"] == 1, str(o))


def test_an_unfinished_attempt_is_not_waiting_on_a_reviewer():
    # Somebody still typing is not somebody waiting for a decision. Counting
    # them makes the queue look longer than any reviewer can act on.
    report = build([attempt("a"), attempt("b", submitted=False)])
    check("an attempt in progress is not in the review queue",
          report["outcomes"]["pending"] == 1, str(report["outcomes"]))


def test_there_is_no_invented_pass_mark():
    report = build([attempt("a", score=95), attempt("b", score=5)])
    check("a page with no decisions reports no advance rate",
          report["outcomes"]["advance_rate"] is None, str(report["outcomes"]))
    check("and no pass rate of any kind", "pass_rate" not in report["scores"],
          str(report["scores"].keys()))


def test_the_advance_rate_is_over_people_looked_at():
    report = build(
        [attempt("a"), attempt("b"), attempt("c"), attempt("d")],
        decisions={
            "a": {"verdict": "advance"},
            "b": {"verdict": "reject"},
            "c": {"verdict": "pending"},
        },
    )
    o = report["outcomes"]
    # One advance of two decisions -- not of four attempts. The two nobody
    # has opened are not rejections.
    check("the advance rate divides by decisions, not attempts",
          o["advance_rate"] == 50.0, str(o))


def test_scheduling_a_live_round_counts_as_advancing():
    report = build([attempt("a")], decisions={"a": {"verdict": "schedule_live"}})
    check("schedule_live is an advance", report["outcomes"]["advance_rate"] == 100.0,
          str(report["outcomes"]))


# =============================================================================
# Scores
# =============================================================================

def test_an_unscored_attempt_is_reported_not_averaged():
    report = build([attempt("a", score=80), attempt("b", score=None)])
    s = report["scores"]
    check("the unscored attempt is counted as unscored", s["unscored"] == 1, str(s))
    check("and left out of the median", s["median"] == 80, str(s))
    check("the scored count is the median's denominator", s["scored"] == 1, str(s))


def test_the_distribution_rides_along():
    report = build([attempt("a", score=10), attempt("b", score=95)])
    buckets = report["scores"]["distribution"]
    check("the page carries a distribution", len(buckets) == 10, str(len(buckets)))
    check("every scored attempt is in it",
          sum(b["count"] for b in buckets) == 2, str(buckets))


def test_an_empty_org_reports_nothing_rather_than_zeroes():
    report = build([], assignments=0)
    s = report["scores"]
    check("no scores means no median", s["median"] is None, str(s))
    check("no scores means no range", s["lowest"] is None and s["highest"] is None, str(s))
    check("no scores means an empty distribution", s["distribution"] == [], str(s))
    check("no decisions means no advance rate",
          report["outcomes"]["advance_rate"] is None, str(report["outcomes"]))


# =============================================================================
# Integrity
# =============================================================================

def test_nobody_watching_is_not_clean():
    report = build([attempt("a"), attempt("b")], permissions={})
    i = report["integrity"]
    check("an unproctored attempt is reported as not monitored",
          i["not_monitored"] == 2, str(i))
    check("and is not filed under no-flags", i["levels"]["none"] == 0, str(i))
    check("and is not in the monitored denominator", i["monitored"] == 0, str(i))


def test_a_watched_clean_attempt_is_clean():
    report = build([attempt("a")], permissions=WATCHED)
    i = report["integrity"]
    check("a watched attempt with no events is clean", i["levels"]["none"] == 1, str(i))
    check("and is in the monitored denominator", i["monitored"] == 1, str(i))
    check("and is not reported as unmonitored", i["not_monitored"] == 0, str(i))


def test_one_restless_candidate_is_not_forty_incidents():
    report = build(
        [attempt("a", events={"tab_switch": 40}), attempt("b", events={"tab_switch": 1})],
        permissions=WATCHED,
    )
    signals = {s["type"]: s for s in report["integrity"]["signals"]}
    check("the breakdown counts attempts, not events",
          signals["tab_switch"]["attempts"] == 2, str(signals))
    check("the share is over monitored attempts",
          signals["tab_switch"]["share"] == 100.0, str(signals))


def test_signals_keep_a_fixed_order():
    report = build(
        [attempt("a", events={"copy_blocked": 9, "face_lost": 1})],
        permissions=WATCHED,
    )
    order = [s["type"] for s in report["integrity"]["signals"]]
    # Ordered by how telling the signal is, not by how often it fired and not
    # alphabetically -- these two are chosen because those three orderings
    # disagree, which an earlier fixture did not and let a sort() through.
    check("a lost face outranks a blocked copy however often each fired",
          order == ["face_lost", "copy_blocked"], str(order))


def test_an_unknown_signal_is_still_reported():
    report = build([attempt("a", events={"nonsense_signal": 2})], permissions=WATCHED)
    types = [s["type"] for s in report["integrity"]["signals"]]
    check("a signal this module has never heard of still appears",
          "nonsense_signal" in types, str(types))


def test_a_signal_with_no_occurrences_is_not_reported():
    report = build([attempt("a", events={"tab_switch": 0})], permissions=WATCHED)
    check("a zero count is not an occurrence",
          report["integrity"]["signals"] == [], str(report["integrity"]["signals"]))


# =============================================================================
# Defence
# =============================================================================

def test_never_asked_is_not_refused():
    report = build([attempt("a"), attempt("b")], permissions={})
    d = report["defence"]
    check("an assessment that never asked contributes nothing", d["asked"] == 0, str(d))
    check("and produces no statuses", d["statuses"] == {}, str(d))


def test_the_defence_statuses_are_counted():
    report = build(
        [
            attempt("a", defence={"status": "completed", "defence_score": 80,
                                  "grounding_score": 90}),
            attempt("b", defence={"status": "skipped"}),
            attempt("c"),
        ],
        permissions=DEFENDED,
    )
    d = report["defence"]
    check("everyone asked is counted", d["asked"] == 3, str(d))
    check("a completed defence is completed", d["statuses"].get("completed") == 1, str(d))
    check("a skipped one is skipped", d["statuses"].get("skipped") == 1, str(d))
    check("one never done is pending", d["statuses"].get("pending") == 1, str(d))


def test_a_grading_outage_is_not_a_zero():
    report = build(
        [
            attempt("a", defence={"status": "completed", "defence_score": 80,
                                  "grounding_score": 90}),
            attempt("b", defence={"status": "completed", "defence_score": None,
                                  "grounding_score": None}),
        ],
        permissions=DEFENDED,
    )
    d = report["defence"]
    check("the ungraded defence is not averaged as zero", d["median_score"] == 80, str(d))
    check("the graded count is the median's denominator", d["graded"] == 1, str(d))


def test_off_code_explanations_are_counted():
    report = build(
        [
            attempt("a", defence={"status": "completed", "defence_score": 70,
                                  "grounding_score": 20}),
            attempt("b", defence={"status": "completed", "defence_score": 70,
                                  "grounding_score": 90}),
        ],
        permissions=DEFENDED,
    )
    check("an explanation that did not match the code is counted",
          report["defence"]["off_code"] == 1, str(report["defence"]))


# =============================================================================
# Through the real route
# =============================================================================

def _seed(*, permissions=None, scores=(90, 50), verdicts=(), other_scores=()):
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    assessment_id = f"ass-{suffix}"

    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [{"id": "s1", "title": "Coding", "questions": [
            {"id": "q1", "type": "coding", "prompt": "Two sum."},
        ]}],
        "permissions": permissions or {},
    }))

    for i, score in enumerate(scores):
        asyncio.run(repo.insert("assignments", {
            "id": f"asg-{suffix}-{i}", "org_id": org, "assessment_id": assessment_id,
            "candidate_username": f"dana-{suffix}-{i}", "status": "submitted",
        }))
        asyncio.run(repo.insert("attempts", {
            "id": f"att-{suffix}-{i}", "org_id": org, "assessment_id": assessment_id,
            "assignment_id": f"asg-{suffix}-{i}",
            "candidate_username": f"dana-{suffix}-{i}", "status": "submitted",
            "overall_score": score, "answers": [], "proctoring_summary": {},
            "submitted_at": "2026-02-01T00:00:00Z",
        }))

    for i, verdict in enumerate(verdicts):
        asyncio.run(repo.insert("decisions", {
            "id": f"att-{suffix}-{i}", "attempt_id": f"att-{suffix}-{i}",
            "org_id": org, "verdict": verdict,
        }))

    if other_scores:
        other_id = f"other-{suffix}"
        asyncio.run(repo.insert("assessments", {
            "id": other_id, "org_id": org, "title": "Another screen",
            "sections": [], "permissions": {},
        }))
        for i, score in enumerate(other_scores):
            asyncio.run(repo.insert("assignments", {
                "id": f"oasg-{suffix}-{i}", "org_id": org, "assessment_id": other_id,
                "candidate_username": f"other-{suffix}-{i}", "status": "submitted",
            }))
            asyncio.run(repo.insert("attempts", {
                "id": f"oatt-{suffix}-{i}", "org_id": org, "assessment_id": other_id,
                "assignment_id": f"oasg-{suffix}-{i}",
                "candidate_username": f"other-{suffix}-{i}", "status": "submitted",
                "overall_score": score, "answers": [], "proctoring_summary": {},
                "submitted_at": "2026-02-01T00:00:00Z",
            }))

    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return assessment_id, employer


def test_the_route_reports_the_org():
    assessment_id, employer = _seed(verdicts=("advance",))
    report = asyncio.run(comms.analytics(user=employer))
    check("the route answers", isinstance(report, dict) and "totals" in report,
          str(report)[:120])
    check("invitations are read", report["totals"]["invited"] == 2, str(report["totals"]))
    check("attempts are read", report["totals"]["started"] == 2, str(report["totals"]))
    check("decisions are read", report["totals"]["reviewed"] == 1, str(report["totals"]))
    check("scores are read", report["scores"]["median"] == 70, str(report["scores"]))
    check("the scope names how many assessments it spans",
          report["scope"]["assessments"] == 1, str(report["scope"]))
    check("an unfiltered page names no assessment",
          report["scope"]["assessment_id"] is None, str(report["scope"]))


def test_the_route_can_be_scoped_to_one_assessment():
    # Two assessments in one org, so the filter has something to exclude. An
    # org with only one makes every scoping assertion pass for free.
    assessment_id, employer = _seed(scores=(90, 50), other_scores=(10, 10, 10))

    everything = asyncio.run(comms.analytics(user=employer))
    check("unfiltered, the page covers both assessments",
          everything["totals"]["started"] == 5, str(everything["totals"]))
    check("and says how many it spans",
          everything["scope"]["assessments"] == 2, str(everything["scope"]))

    report = asyncio.run(comms.analytics(assessment_id=assessment_id, user=employer))
    check("the scope carries the assessment",
          report["scope"]["assessment_id"] == assessment_id, str(report["scope"]))
    check("and its title, so the page can say what it is about",
          report["scope"]["assessment_title"] == "Screen", str(report["scope"]))
    check("the filter reaches the attempts",
          report["totals"]["started"] == 2, str(report["totals"]))
    check("and the invitations",
          report["totals"]["invited"] == 2, str(report["totals"]))
    check("and the scores", report["scores"]["median"] == 70, str(report["scores"]))


def test_one_org_cannot_read_another():
    _, mine = _seed(scores=(90, 80, 70))
    _, theirs = _seed(scores=(10,))
    report = asyncio.run(comms.analytics(user=theirs))
    check("the figures cover this org only",
          report["totals"]["started"] == 1, str(report["totals"]))
    check("and nobody else's scores", report["scores"]["median"] == 10,
          str(report["scores"]))


def test_an_org_with_nothing_yet():
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    employer = PublicUser(
        id=f"e-{suffix}", username=f"new-{suffix}",
        email=f"n{suffix}@example.com", role="employer_admin", org_id=f"org-{suffix}",
    )
    report = asyncio.run(comms.analytics(user=employer))
    check("a brand new org does not 500", report["totals"]["invited"] == 0,
          str(report["totals"]))
    check("and reports no median rather than zero",
          report["scores"]["median"] is None, str(report["scores"]))
    assert repo is not None


if __name__ == "__main__":
    print("=" * 62)
    print("EMPLOYER ANALYTICS -- funnel, outcomes, integrity, defence")
    print("=" * 62)

    test_the_funnel_counts_each_stage()
    test_a_pending_verdict_is_not_a_review()
    test_a_timestamp_is_enough_on_its_own()
    test_an_expired_attempt_still_submitted()
    test_an_attempt_closed_by_the_sweep_counts()

    test_the_backlog_is_the_whole_backlog()
    test_an_unfinished_attempt_is_not_waiting_on_a_reviewer()
    test_there_is_no_invented_pass_mark()
    test_the_advance_rate_is_over_people_looked_at()
    test_scheduling_a_live_round_counts_as_advancing()

    test_an_unscored_attempt_is_reported_not_averaged()
    test_the_distribution_rides_along()
    test_an_empty_org_reports_nothing_rather_than_zeroes()

    test_nobody_watching_is_not_clean()
    test_a_watched_clean_attempt_is_clean()
    test_one_restless_candidate_is_not_forty_incidents()
    test_signals_keep_a_fixed_order()
    test_an_unknown_signal_is_still_reported()
    test_a_signal_with_no_occurrences_is_not_reported()

    test_never_asked_is_not_refused()
    test_the_defence_statuses_are_counted()
    test_a_grading_outage_is_not_a_zero()
    test_off_code_explanations_are_counted()

    test_the_route_reports_the_org()
    test_the_route_can_be_scoped_to_one_assessment()
    test_one_org_cannot_read_another()
    test_an_org_with_nothing_yet()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
