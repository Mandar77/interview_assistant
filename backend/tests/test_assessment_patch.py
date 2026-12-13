"""
Every author-settable assessment field survives a PATCH.
Location: backend/tests/test_assessment_patch.py

Run: python tests/test_assessment_patch.py

The defect this exists to stop happening a third time
-----------------------------------------------------
`UpdateAssessmentRequest` is a hand-maintained list of the fields a PATCH
accepts. Pydantic IGNORES an unknown key rather than refusing it, so a field
on `Assessment` that nobody adds here fails in the quietest way available:
the request returns 200, the response carries the old value, and the control
in the builder springs back to where it was. Nothing is logged and no test
goes red.

Three fields had drifted when this was written: `duration_min`, which had
never been patchable since the day it was added; and `scorecard_criteria`
and `blind_review`, both added with the reviewer features. The blind-review
toggle was wired to the builder, shown in the UI, covered by a frontend test
asserting it CALLS patch -- and did nothing at all, because nobody tested the
round trip. It was caught by driving the live deployment, not by the suite.

So the first test below is a drift check rather than a list of fields: it
compares the two models and fails when they diverge. A per-field test would
need somebody to remember to add a case, which is the thing that did not
happen.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from models.platform_schemas import Assessment, AssessmentStatus, PublicUser  # noqa: E402
from services.assessment_service import routes as assessments  # noqa: E402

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


#: Fields the server owns. An author never sends these and the route would be
#: wrong to accept them -- `org_id` especially, which is the tenant boundary.
SERVER_OWNED = {"id", "org_id", "created_by", "created_at", "template_id"}


def test_the_patch_model_has_not_drifted():
    author_settable = set(Assessment.model_fields) - SERVER_OWNED
    patchable = set(assessments.UpdateAssessmentRequest.model_fields)
    missing = sorted(author_settable - patchable)
    check(
        "every author-settable Assessment field is patchable",
        not missing,
        f"not accepted by PATCH: {missing} -- add them to UpdateAssessmentRequest",
    )


def test_the_patch_model_cannot_set_what_the_server_owns():
    patchable = set(assessments.UpdateAssessmentRequest.model_fields)
    leaked = sorted(patchable & SERVER_OWNED)
    # org_id in particular: accepting it from a request body would let an
    # author move an assessment into somebody else's organisation.
    check("the tenant and identity fields are not patchable", not leaked, str(leaked))


def _seed():
    suffix = uuid.uuid4().hex[:8]
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=f"org-{suffix}",
    )
    created = asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Screen"), employer
    ))
    return created.id, employer


def _patch(assessment_id, employer, **fields):
    return asyncio.run(assessments.update_assessment(
        assessment_id,
        assessments.UpdateAssessmentRequest(**fields),
        employer,
    ))


def test_blind_review_survives_the_round_trip():
    # The one that shipped broken. The response is what the builder stores,
    # so asserting on it is asserting what the author would see.
    assessment_id, employer = _seed()
    on = _patch(assessment_id, employer, blind_review=True)
    check("turning blind review on sticks", on.blind_review is True, str(on.blind_review))

    fetched = asyncio.run(assessments.get_assessment(assessment_id, employer))
    check("and is still on when the assessment is read back",
          fetched.blind_review is True, str(fetched.blind_review))

    off = _patch(assessment_id, employer, blind_review=False)
    # `updates` drops None, not False -- so turning it back off has to work,
    # and would not if the filter were truthiness.
    check("turning it back off sticks too", off.blind_review is False, str(off.blind_review))


def test_scorecard_criteria_survive_the_round_trip():
    assessment_id, employer = _seed()
    patched = _patch(assessment_id, employer, scorecard_criteria=["SQL", "Debugging"])
    check("an assessment's own scorecard criteria stick",
          patched.scorecard_criteria == ["SQL", "Debugging"],
          str(patched.scorecard_criteria))


def test_duration_survives_the_round_trip():
    assessment_id, employer = _seed()
    patched = _patch(assessment_id, employer, duration_min=45)
    check("a custom window sticks", patched.duration_min == 45, str(patched.duration_min))
    check("and is what the assessment reports",
          patched.total_duration_min() == 45, str(patched.total_duration_min()))


def test_the_fields_that_already_worked_still_do():
    assessment_id, employer = _seed()
    patched = _patch(
        assessment_id, employer,
        title="Renamed",
        status=AssessmentStatus.PUBLISHED,
        permissions={"require_code_defence": True},
    )
    check("the title sticks", patched.title == "Renamed", patched.title)
    check("the status sticks", patched.status == AssessmentStatus.PUBLISHED, str(patched.status))
    check("permissions stick", patched.permissions.require_code_defence is True)


def test_one_patch_can_carry_several_fields():
    # The builder sends one field at a time today, but the toggle that
    # shipped broken sat next to permissions in the same request shape.
    assessment_id, employer = _seed()
    patched = _patch(
        assessment_id, employer,
        blind_review=True,
        scorecard_criteria=["Role fit"],
        permissions={"watermark": True},
    )
    check("every field in one PATCH is applied",
          patched.blind_review is True
          and patched.scorecard_criteria == ["Role fit"]
          and patched.permissions.watermark is True,
          f"{patched.blind_review} {patched.scorecard_criteria} {patched.permissions.watermark}")


def test_an_unknown_field_is_still_ignored_rather_than_fatal():
    # Pydantic's default. Worth pinning: if it ever became an error, an older
    # client sending a field this build does not know would start failing.
    assessment_id, employer = _seed()
    req = assessments.UpdateAssessmentRequest(**{"title": "Fine", "not_a_field": 1})
    check("an unknown key does not raise", req.title == "Fine")
    check("and is not carried into the update",
          "not_a_field" not in req.model_dump(exclude_unset=True))


if __name__ == "__main__":
    print("=" * 62)
    print("ASSESSMENT PATCH -- every author-settable field survives")
    print("=" * 62)

    test_the_patch_model_has_not_drifted()
    test_the_patch_model_cannot_set_what_the_server_owns()
    test_blind_review_survives_the_round_trip()
    test_scorecard_criteria_survive_the_round_trip()
    test_duration_survives_the_round_trip()
    test_the_fields_that_already_worked_still_do()
    test_one_patch_can_carry_several_fields()
    test_an_unknown_field_is_still_ignored_rather_than_fatal()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
