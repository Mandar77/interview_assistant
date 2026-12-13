"""
Cohort standing: where one score sits among everyone else's.
Location: backend/tests/test_cohort_benchmark.py

Run: python tests/test_cohort_benchmark.py

Why this file exists
--------------------
A raw score is a measurement without a unit. "72" is the best result an
employer has had or the worst, depending entirely on an assessment's own
scale, and the panel rendered both identically. The arithmetic that fixes
that is trivial; what is not trivial is refusing to report it when it would
mislead, and that is most of what is checked below.

The four properties worth protecting
------------------------------------
**Unscored is not zero.** An attempt still in progress has no score. Counting
it as a zero would lift every real submission's percentile for free, and the
candidate who happened to be slowest would be silently inflating everyone
else's standing.

**A cohort of one is not a cohort.** `compared: false`, no percentile. The
panel renders that differently from a middling result, and it has to, because
"nobody to compare against" and "compared, and they are average" are opposite
pieces of news.

**Nobody gets 100th percentile in their own cohort.** You cannot outrank
yourself. A reviewer shown "100th" reads "beat everyone", which is not what
being top of three means.

**Ties are ties.** Two candidates who scored 71 get the same number in any
order. Without that, a percentile depends on the order the database returned
rows in, which is a number that changes when nothing changed.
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
from services.comms_service import benchmark as bench  # noqa: E402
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


def attempts(*scores, prefix="a"):
    """Attempts carrying these scores. `None` means not scored yet."""
    return [
        {"id": f"{prefix}{i}", "overall_score": s, "status": "submitted"}
        for i, s in enumerate(scores)
    ]


# =============================================================================
# The pure module
# =============================================================================

def test_an_unscored_attempt_is_not_a_zero():
    cohort = bench.Cohort(attempts(80, 60, None, None))
    check("unscored attempts are left out of the cohort", cohort.size == 2,
          f"size={cohort.size}")

    # With the two Nones counted as zeros the 60 would sit above half the
    # cohort; with them left out it sits below the 80 and nothing else.
    standing = cohort.standing_for_score(60)
    check("an unscored attempt does not inflate anyone's percentile",
          standing.percentile == 25.0, f"percentile={standing.percentile}")

    check("an attempt with no score has no standing",
          cohort.standing({"id": "a2", "overall_score": None}).compared is False)
    # The public helper is reachable without going through an attempt row, so
    # it carries the same refusal rather than relying on its caller's.
    check("asking where no score sits answers nothing",
          cohort.standing_for_score(None).compared is False)


def test_a_cohort_of_one_is_not_a_cohort():
    alone = bench.Cohort(attempts(72))
    standing = alone.standing({"id": "a0", "overall_score": 72})
    check("one submission reports no comparison", standing.compared is False)
    check("one submission reports no percentile", standing.percentile is None)
    check("one submission reports no rank", standing.rank is None)
    # Zero would read as a cohort size, and an empty one at that.
    check("an uncompared standing carries no cohort size",
          standing.cohort_size == 0, f"cohort_size={standing.cohort_size}")

    check("an empty panel reports no comparison",
          bench.Cohort([]).standing({"id": "x", "overall_score": 50}).compared is False)


def test_nobody_outranks_themselves():
    cohort = bench.Cohort(attempts(90, 70, 50))
    top = cohort.standing({"id": "a0", "overall_score": 90})
    bottom = cohort.standing({"id": "a2", "overall_score": 50})

    check("the top of the cohort is not reported as the 100th percentile",
          top.percentile is not None and top.percentile < 100,
          f"percentile={top.percentile}")
    check("the bottom of the cohort is not reported as the 0th percentile",
          bottom.percentile is not None and bottom.percentile > 0,
          f"percentile={bottom.percentile}")
    # Mid-rank over three: 2.5/3 and 0.5/3.
    check("the top of three is the 83rd percentile", top.percentile == 83.3,
          f"percentile={top.percentile}")
    check("the bottom of three is the 16th percentile", bottom.percentile == 16.7,
          f"percentile={bottom.percentile}")


def test_ties_are_ties():
    forwards = bench.Cohort(attempts(71, 71, 40))
    backwards = bench.Cohort(attempts(40, 71, 71))

    a = forwards.standing({"id": "a0", "overall_score": 71})
    b = forwards.standing({"id": "a1", "overall_score": 71})
    check("two candidates on the same score get the same percentile",
          a.percentile == b.percentile, f"{a.percentile} vs {b.percentile}")
    check("two candidates on the same score get the same rank",
          a.rank == b.rank == 1, f"{a.rank} vs {b.rank}")
    # a1 is a 71 in both cohorts; only the order of the rows differs.
    check("the order rows arrive in changes nothing",
          backwards.standing({"id": "a1", "overall_score": 71}).percentile == a.percentile,
          f"{backwards.standing({'id': 'a1', 'overall_score': 71}).percentile} vs {a.percentile}")


def test_rank_counts_people_above():
    cohort = bench.Cohort(attempts(90, 80, 80, 60))
    check("the best score ranks first",
          cohort.standing({"id": "a0", "overall_score": 90}).rank == 1)
    check("a tie for second ranks both second",
          cohort.standing({"id": "a1", "overall_score": 80}).rank == 2)
    # Competition ranking: the tie consumes a place, so last of four is 4th.
    check("the tie consumes a place, so the last of four ranks fourth",
          cohort.standing({"id": "a3", "overall_score": 60}).rank == 4,
          str(cohort.standing({"id": "a3", "overall_score": 60}).rank))


def test_a_thin_cohort_says_so():
    thin = bench.Cohort(attempts(*range(10, 10 + bench.MEANINGFUL_COHORT - 1)))
    wide = bench.Cohort(attempts(*range(10, 10 + bench.MEANINGFUL_COHORT)))
    check("a cohort below the threshold is marked thin",
          thin.standing({"id": "a0", "overall_score": 10}).thin is True)
    check("a cohort at the threshold is not marked thin",
          wide.standing({"id": "a0", "overall_score": 10}).thin is False)
    check("the cohort size is always reported, so a reader has the denominator",
          wide.standing({"id": "a0", "overall_score": 10}).cohort_size
          == bench.MEANINGFUL_COHORT)


def test_an_outsider_cannot_borrow_a_position():
    # An attempt at a different assessment, whose score happens to match one
    # in this cohort. Reading by score alone would hand it a standing it has
    # no claim to.
    cohort = bench.Cohort(attempts(90, 70, 50))
    outsider = {"id": "someone-elses-attempt", "overall_score": 70}
    check("an attempt outside the cohort gets no standing",
          cohort.standing(outsider).compared is False)
    check("a member with the same score does get one",
          cohort.standing({"id": "a1", "overall_score": 70}).compared is True)


def test_the_median_comes_with_the_percentile():
    cohort = bench.Cohort(attempts(90, 70, 50))
    standing = cohort.standing({"id": "a0", "overall_score": 90})
    check("the cohort's median rides along", standing.median == 70,
          f"median={standing.median}")


def test_the_distribution_covers_every_score():
    rows = attempts(0, 5, 50, 99, 100)
    buckets = bench.distribution(rows, buckets=10)
    check("the distribution has one bucket per tenth", len(buckets) == 10)
    check("every scored attempt lands somewhere",
          sum(b["count"] for b in buckets) == 5,
          str(sum(b["count"] for b in buckets)))
    # A perfect score must not fall off the end into an eleventh bucket.
    check("a perfect score lands in the top bucket", buckets[-1]["count"] == 2,
          str(buckets[-1]))
    check("the lowest bucket holds the two lowest scores", buckets[0]["count"] == 2,
          str(buckets[0]))
    check("an empty cohort has no distribution rather than ten empty buckets",
          bench.distribution([]) == [])


def test_only_numbers_are_scores():
    # `True` is an int in Python, and a stray boolean in a jsonb column would
    # otherwise rank as a score of one.
    check("a boolean overall_score is not counted",
          bench.Cohort([{"id": "x", "overall_score": True}]).size == 0)
    # A jsonb column holds whatever was written to it. A numeric string would
    # convert cleanly and rank silently, which is the worst of the options.
    mixed = bench.Cohort([
        {"id": "x", "overall_score": "72"},
        {"id": "y", "overall_score": 50},
    ])
    check("a string overall_score is not counted", mixed.size == 1,
          f"size={mixed.size}")


def test_a_score_outside_the_range_still_lands_somewhere():
    # overall_score is documented as 0-100 and nothing enforces it. A stored
    # 120 must not throw an IndexError in the one place these are bucketed,
    # because that takes the whole drawer away from the reviewer.
    buckets = bench.distribution(attempts(120, -5, 50), buckets=10)
    check("an impossible high score lands in the top bucket",
          buckets[-1]["count"] == 1, str(buckets[-1]))
    check("an impossible low score lands in the bottom bucket",
          buckets[0]["count"] == 1, str(buckets[0]))
    check("nothing is lost on the way",
          sum(b["count"] for b in buckets) == 3,
          str(sum(b["count"] for b in buckets)))


# =============================================================================
# Through the real route
# =============================================================================

def _seed(scores, *, extra_assessment_scores=()):
    """An org with one assessment and one attempt per score."""
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    assessment_id = f"ass-{suffix}"
    other_id = f"other-{suffix}"

    for aid in (assessment_id, other_id):
        asyncio.run(repo.insert("assessments", {
            "id": aid, "org_id": org, "title": f"Screen {aid}",
            "sections": [{"id": "s1", "title": "Coding", "questions": [
                {"id": "q1", "type": "coding", "prompt": "Two sum."},
            ]}],
            "permissions": {},
        }))

    def add(aid, score, i, tag):
        asyncio.run(repo.insert("attempts", {
            "id": f"att-{suffix}-{tag}{i}", "org_id": org, "assessment_id": aid,
            "assignment_id": f"asg-{suffix}-{tag}{i}",
            "candidate_username": f"dana-{suffix}-{tag}{i}",
            "status": "submitted" if score is not None else "started",
            "overall_score": score, "answers": [], "proctoring_summary": {},
            "submitted_at": f"2026-01-0{(i % 9) + 1}T00:00:00Z",
        }))

    for i, score in enumerate(scores):
        add(assessment_id, score, i, "m")
    for i, score in enumerate(extra_assessment_scores):
        add(other_id, score, i, "o")

    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return assessment_id, employer


def test_the_panel_reports_a_standing():
    assessment_id, employer = _seed([90, 70, 50, 50, 30])
    rows = asyncio.run(comms.list_candidates(assessment_id=assessment_id, user=employer))
    check("every row carries a standing",
          all("benchmark" in r for r in rows), str(rows[0].keys()) if rows else "no rows")

    by_score = {r["overall_score"]: r["benchmark"] for r in rows}
    check("the panel compared the cohort", by_score[90]["compared"] is True)
    check("the panel reports the cohort size", by_score[90]["cohort_size"] == 5,
          str(by_score[90]))
    check("the top score ranks first", by_score[90]["rank"] == 1)
    check("a five-strong cohort is not thin", by_score[90]["thin"] is False)
    check("the standing is JSON, not a dataclass",
          isinstance(by_score[90]["percentile"], float), str(by_score[90]))


def test_an_unfiltered_panel_does_not_rank_across_assessments():
    # Two assessments, same org. Ranking a score on one against a score on the
    # other compares answers to different problems, which is why the panel
    # refuses rather than producing a plausible-looking number.
    _seed([90, 70, 50], extra_assessment_scores=[95, 10])
    employer = _seed([80, 60])[1]
    rows = asyncio.run(comms.list_candidates(user=employer))
    check("an unfiltered panel compares nobody",
          all(r["benchmark"]["compared"] is False for r in rows),
          str([r["benchmark"] for r in rows]))


def test_the_panel_leaves_other_assessments_out_of_the_cohort():
    assessment_id, employer = _seed([90, 70, 50], extra_assessment_scores=[95, 10, 5, 1])
    rows = asyncio.run(comms.list_candidates(assessment_id=assessment_id, user=employer))
    check("the cohort is this assessment's candidates only",
          all(r["benchmark"]["cohort_size"] == 3 for r in rows),
          str([r["benchmark"]["cohort_size"] for r in rows]))


def test_an_in_progress_attempt_is_not_ranked():
    assessment_id, employer = _seed([90, 70, None])
    rows = asyncio.run(comms.list_candidates(assessment_id=assessment_id, user=employer))
    unscored = [r for r in rows if r["overall_score"] is None]
    check("the in-progress attempt is on the panel", len(unscored) == 1, str(rows))
    check("the in-progress attempt has no standing",
          unscored[0]["benchmark"]["compared"] is False, str(unscored[0]["benchmark"]))
    scored_rows = [r for r in rows if r["overall_score"] is not None]
    check("it is also kept out of everyone else's cohort",
          all(r["benchmark"]["cohort_size"] == 2 for r in scored_rows),
          str([r["benchmark"]["cohort_size"] for r in scored_rows]))


def test_the_drawer_shows_the_shape_behind_the_number():
    assessment_id, employer = _seed([90, 70, 50, 50, 30])
    rows = asyncio.run(comms.list_candidates(assessment_id=assessment_id, user=employer))
    target = next(r for r in rows if r["overall_score"] == 70)
    detail = asyncio.run(comms.candidate_detail(target["attempt_id"], user=employer))

    check("the drawer carries a standing", "benchmark" in detail, str(detail.keys()))
    check("the drawer agrees with the table",
          detail["benchmark"]["percentile"] == target["benchmark"]["percentile"],
          f"{detail['benchmark']} vs {target['benchmark']}")
    check("the drawer carries a distribution",
          len(detail["benchmark"]["distribution"]) == 10,
          str(detail["benchmark"].get("distribution")))
    check("every cohort member is in the distribution",
          sum(b["count"] for b in detail["benchmark"]["distribution"]) == 5,
          str(detail["benchmark"]["distribution"]))


if __name__ == "__main__":
    print("=" * 62)
    print("COHORT STANDING -- percentile, rank and distribution")
    print("=" * 62)

    test_an_unscored_attempt_is_not_a_zero()
    test_a_cohort_of_one_is_not_a_cohort()
    test_nobody_outranks_themselves()
    test_ties_are_ties()
    test_rank_counts_people_above()
    test_a_thin_cohort_says_so()
    test_an_outsider_cannot_borrow_a_position()
    test_the_median_comes_with_the_percentile()
    test_the_distribution_covers_every_score()
    test_only_numbers_are_scores()
    test_a_score_outside_the_range_still_lands_somewhere()

    test_the_panel_reports_a_standing()
    test_an_unfiltered_panel_does_not_rank_across_assessments()
    test_the_panel_leaves_other_assessments_out_of_the_cohort()
    test_an_in_progress_attempt_is_not_ranked()
    test_the_drawer_shows_the_shape_behind_the_number()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
