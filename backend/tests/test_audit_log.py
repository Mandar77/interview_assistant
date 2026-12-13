"""
The audit log: who did what, append-only.
Location: backend/tests/test_audit_log.py

Run: python tests/test_audit_log.py

Why
---
docs/EXTENSION_ROADMAP.md lists an audit log among Phase 9's core tables and
nothing was ever written. Everything an employer does to a candidate's record
-- publishing an assessment, assigning it, advancing or rejecting somebody,
filing a review -- happened and left no trace beyond the row it changed. "Who
rejected this candidate, and when" had no answer.

The properties worth protecting
-------------------------------
**A logging failure never fails the act.** A recruiter's rejection does not
get rolled back because a write timed out. `record` returns False instead of
raising, so a caller can tell "logged" from "happened, and we could not log
it" without the second one undoing the first.

**Identifiers, not contents.** An entry names the actor, the action and the
thing acted on. It does not carry a candidate's answers, an email address, or
an assessment's questions. The log outlives the rows a deletion request can
reach, and data_rights.py already set the rule in its own deletion log: an
audit line must not reintroduce the identifier the deletion removed.

**Append only.** No update, no delete, no endpoint offering either.

**One act, one entry.** Assigning to twelve candidates is one click and one
entry with a count, not twelve entries burying everything else.

**Newest first, whichever database you are on.** The two repositories order
differently when a field is absent, and a log whose order depends on your
backend is not a log you can read.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.CRITICAL)

from db import get_repository  # noqa: E402
from models.platform_schemas import (  # noqa: E402
    AssessmentStatus,
    DecisionRequest,
    PublicUser,
    RecruiterVerdict,
    ReviewRequest,
)
from services.assessment_service import routes as assessments  # noqa: E402
from services.comms_service import audit  # noqa: E402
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


class ExplodingRepo:
    """A repository whose writes always fail."""

    async def insert(self, *a, **kw):
        raise RuntimeError("the database is down")


# =============================================================================
# The pure module
# =============================================================================

def test_a_logging_failure_does_not_raise():
    landed = asyncio.run(
        audit.record(
            ExplodingRepo(), org_id="o1", actor_id="u1", actor_username="ann",
            action="decision.recorded", target_type="attempt", target_id="att-1",
        )
    )
    # The act already happened. A failed entry is a gap worth knowing about,
    # not a reason to undo somebody's decision.
    check("a failed write returns False rather than raising", landed is False)


def test_a_successful_write_says_so():
    class Collecting:
        def __init__(self):
            self.rows = []

        async def insert(self, collection, row):
            self.rows.append((collection, row))

    repo = Collecting()
    landed = asyncio.run(
        audit.record(
            repo, org_id="o1", actor_id="u1", actor_username="ann",
            action="review.filed", target_type="attempt", target_id="att-1",
            detail={"verdict": "advance"},
        )
    )
    check("a successful write returns True", landed is True)
    check("it goes in the audit collection", repo.rows[0][0] == audit.COLLECTION,
          repo.rows[0][0])
    row = repo.rows[0][1]
    for field in ("org_id", "actor_id", "actor_username", "action", "target_type",
                  "target_id", "detail", "at"):
        check(f"the entry carries {field}", field in row, str(row.keys()))


def test_detail_is_bounded_and_impersonal():
    long_value = "x" * 5000
    safe = audit._safe_detail({
        "verdict": "advance",
        "count": 12,
        "flag": True,
        "nothing": None,
        "fields": ["permissions", "status"],
        "essay": long_value,
    })
    check("a number survives as a number", safe["count"] == 12, str(safe))
    check("a boolean survives as a boolean", safe["flag"] is True, str(safe))
    check("a None survives as a None", safe["nothing"] is None, str(safe))
    check("a list of names survives", safe["fields"] == ["permissions", "status"],
          str(safe["fields"]))
    # An unbounded field here is an unbounded table later, and the one thing
    # likely to be long is somebody's words about a person.
    # The literal, not the constant. Asserting against MAX_DETAIL_CHARS is
    # self-fulfilling -- the cap could be raised to 5,000 and this would
    # still pass, which is the whole point of having a cap.
    check("a long string is truncated to 200 characters",
          len(safe["essay"]) == 200, len(safe["essay"]))


def test_detail_caps_how_many_keys_it_keeps():
    safe = audit._safe_detail({f"k{i}": i for i in range(50)})
    check("the key count is capped", len(safe) == audit.MAX_DETAIL_KEYS, len(safe))


def test_a_non_dict_detail_is_not_stored():
    check("a string detail becomes nothing", audit._safe_detail("oops") == {})
    check("and so does None", audit._safe_detail(None) == {})


def test_actions_read_as_sentences():
    check("a known action has a phrase",
          audit.describe("decision.recorded") == "recorded a decision",
          audit.describe("decision.recorded"))
    # Refusing to log something because the vocabulary is stale is the wrong
    # failure, so an unknown action still renders -- as itself.
    check("an unknown action renders as its own name",
          audit.describe("something.new") == "something.new")


def test_entries_come_back_newest_first():
    entries = [
        {"action": "a", "at": "2026-01-01T00:00:00Z"},
        {"action": "c", "at": "2026-03-01T00:00:00Z"},
        {"action": "b", "at": "2026-02-01T00:00:00Z"},
    ]
    order = [e["action"] for e in audit.readable(entries)]
    check("newest first", order == ["c", "b", "a"], str(order))
    check("each carries a readable phrase",
          all("description" in e for e in audit.readable(entries)))


def test_an_entry_with_no_timestamp_does_not_crash_the_log():
    entries = [{"action": "a"}, {"action": "b", "at": "2026-02-01T00:00:00Z"}]
    order = [e["action"] for e in audit.readable(entries)]
    check("a timestampless entry sorts last rather than exploding",
          order == ["b", "a"], str(order))


# =============================================================================
# Through the real routes
# =============================================================================

def _seed():
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return org, employer, suffix, repo


def _log(user, **kw):
    return asyncio.run(comms.read_audit(user=user, **kw))


def test_creating_publishing_and_assigning_are_recorded():
    org, employer, suffix, repo = _seed()

    created = asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Backend Screen"), employer
    ))
    asyncio.run(assessments.update_assessment(
        created.id,
        assessments.UpdateAssessmentRequest(status=AssessmentStatus.PUBLISHED),
        employer,
    ))
    asyncio.run(repo.insert("users", {
        "id": f"c-{suffix}", "username": f"dana-{suffix}", "org_id": org,
    }))
    asyncio.run(assessments.assign_assessment(
        created.id,
        assessments.AssignRequest(candidate_usernames=[f"dana-{suffix}", f"sam-{suffix}"]),
        employer,
    ))

    actions = [e["action"] for e in _log(employer)["entries"]]
    for expected in ("assessment.created", "assessment.published", "assessment.assigned"):
        check(f"{expected} is recorded", expected in actions, str(actions))

    assign = next(e for e in _log(employer)["entries"]
                  if e["action"] == "assessment.assigned")
    # One click, one entry. Twelve would bury everything else.
    check("assigning to two candidates is one entry with a count",
          assign["detail"].get("candidates") == 2, str(assign["detail"]))


def test_an_ordinary_edit_logs_field_names_and_not_values():
    _, employer, _, _ = _seed()
    created = asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Screen"), employer
    ))
    asyncio.run(assessments.update_assessment(
        created.id,
        assessments.UpdateAssessmentRequest(
            permissions={"block_copy_paste": True, "watermark": True}
        ),
        employer,
    ))
    entry = next(e for e in _log(employer)["entries"]
                 if e["action"] == "assessment.updated")
    check("the changed field is named",
          entry["detail"].get("fields") == ["permissions"], str(entry["detail"]))
    # An entry carrying the new sections would put the whole question set in
    # the log every time somebody toggled a checkbox.
    check("its value is not in the entry", "block_copy_paste" not in str(entry),
          str(entry))
    check("publishing is a different action from editing",
          entry["action"] != "assessment.published")


def test_deleting_keeps_the_title_the_row_took_with_it():
    _, employer, _, _ = _seed()
    created = asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Doomed Screen"), employer
    ))
    asyncio.run(assessments.delete_assessment(created.id, employer))
    entry = next(e for e in _log(employer)["entries"]
                 if e["action"] == "assessment.deleted")
    # After a delete the row that held the title is gone, and an entry naming
    # only a uuid tells a later reader nothing.
    check("the deleted assessment's title is in the entry",
          entry["detail"].get("title") == "Doomed Screen", str(entry["detail"]))


def test_decisions_and_reviews_are_recorded():
    org, employer, suffix, repo = _seed()
    attempt_id = f"att-{suffix}"
    assessment_id = f"ass-{suffix}"
    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [], "permissions": {},
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
        "assignment_id": f"asg-{suffix}", "candidate_username": f"dana-{suffix}",
        "status": "submitted", "overall_score": 72, "answers": [],
        "proctoring_summary": {}, "submitted_at": "2026-02-01T00:00:00Z",
    }))

    asyncio.run(comms.record_review(
        ReviewRequest(
            attempt_id=attempt_id, verdict=RecruiterVerdict.ADVANCE,
            ratings={"Role fit": 4}, note="a note that must not be logged",
        ),
        employer,
    ))
    asyncio.run(comms.record_decision(
        DecisionRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.REJECT),
        employer,
    ))

    entries = _log(employer)["entries"]
    review = next(e for e in entries if e["action"] == "review.filed")
    decision = next(e for e in entries if e["action"] == "decision.recorded")

    # .get(), not [] -- a missing key would raise out of check() and take
    # every later test in this file with it, so one broken expectation would
    # hide all the others.
    check("the review's verdict is recorded",
          review["detail"].get("verdict") == "advance", str(review["detail"]))
    check("and how many criteria were rated",
          review["detail"].get("rated") == 1, str(review["detail"]))
    # A note is somebody's words about a person. It belongs in the review row,
    # which a deletion request can reach; the log outlives it.
    check("the review's note is NOT in the log",
          "must not be logged" not in str(entries), str(entries)[:200])

    check("the decision's verdict is recorded",
          decision["detail"].get("verdict") == "reject", str(decision["detail"]))
    check("the attempt it was about is named",
          decision["target_id"] == attempt_id, str(decision))
    check("and who made it", decision["actor_username"] == employer.username,
          str(decision))


def test_an_invite_does_not_log_the_email_address():
    org, employer, suffix, repo = _seed()
    assessment_id = f"ass-{suffix}"
    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [], "permissions": {},
    }))
    asyncio.run(comms.send_invite(
        comms.SendInviteRequest(
            candidate_email="dana@example.com",
            candidate_name="Dana",
            assessment_id=assessment_id,
        ),
        employer,
    ))
    entries = _log(employer)["entries"]
    check("the invite is recorded",
          any(e["action"] == "invite.sent" for e in entries), str(entries)[:200])
    # The single most personal thing this route touches, and the log outlives
    # the rows a deletion request can reach.
    check("the address is not in the log",
          "dana@example.com" not in str(entries), str(entries)[:300])


def test_one_org_cannot_read_anothers_log():
    _, mine, _, _ = _seed()
    _, theirs, _, _ = _seed()
    asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Private Screen"), mine
    ))
    entries = _log(theirs)["entries"]
    check("another org's acts are not in my log",
          not any("Private Screen" in str(e) for e in entries), str(entries)[:200])
    check("and my own org sees them",
          any("Private Screen" in str(e) for e in _log(mine)["entries"]))


def test_the_log_filters_and_counts_honestly():
    _, employer, _, _ = _seed()
    first = asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="One"), employer
    ))
    asyncio.run(assessments.create_assessment(
        assessments.CreateAssessmentRequest(title="Two"), employer
    ))
    asyncio.run(assessments.delete_assessment(first.id, employer))

    everything = _log(employer)
    check("the log holds every act", everything["total"] == 3, str(everything["total"]))
    check("the actions seen are listed, so a filter can be built from them",
          set(everything["actions"]) == {"assessment.created", "assessment.deleted"},
          str(everything["actions"]))

    by_action = _log(employer, action="assessment.deleted")
    check("the action filter filters",
          [e["action"] for e in by_action["entries"]] == ["assessment.deleted"],
          str([e["action"] for e in by_action["entries"]]))

    by_target = _log(employer, target_id=first.id)
    check("the target filter filters",
          all(e["target_id"] == first.id for e in by_target["entries"]),
          str(by_target["entries"]))


def test_a_page_says_how_long_the_log_really_is():
    _, employer, _, _ = _seed()
    for i in range(5):
        asyncio.run(assessments.create_assessment(
            assessments.CreateAssessmentRequest(title=f"Screen {i}"), employer
        ))
    page = _log(employer, limit=2)
    check("the page is capped", len(page["entries"]) == 2, str(len(page["entries"])))
    # A page showing 2 of 5 that reported "2" would imply the log is 2 long.
    check("but the total is the whole log", page["total"] == 5, str(page["total"]))
    # The cap is applied after sorting, so a page of 2 is the most recent 2.
    titles = [e["detail"].get("title") for e in page["entries"]]
    check("and it is the most recent entries", titles == ["Screen 4", "Screen 3"],
          str(titles))


def test_the_log_is_append_only():
    # No endpoint edits or removes an entry, and there is deliberately none:
    # a log somebody can edit is a document with a suggestive name.
    # Asked of the router rather than the module: `dir()` also finds the
    # imported `audit` module itself, which made an earlier version of this
    # fail for a reason that had nothing to do with the claim.
    methods = set()
    paths = []
    for route in comms.router.routes:
        if "audit" in getattr(route, "path", ""):
            paths.append(route.path)
            methods |= set(getattr(route, "methods", set()))
    check("there is an audit endpoint", paths == ["/audit"], str(paths))
    check("and it only reads", methods == {"GET"}, str(methods))


if __name__ == "__main__":
    print("=" * 62)
    print("AUDIT LOG -- who did what, append-only")
    print("=" * 62)

    test_a_logging_failure_does_not_raise()
    test_a_successful_write_says_so()
    test_detail_is_bounded_and_impersonal()
    test_detail_caps_how_many_keys_it_keeps()
    test_a_non_dict_detail_is_not_stored()
    test_actions_read_as_sentences()
    test_entries_come_back_newest_first()
    test_an_entry_with_no_timestamp_does_not_crash_the_log()

    test_creating_publishing_and_assigning_are_recorded()
    test_an_ordinary_edit_logs_field_names_and_not_values()
    test_deleting_keeps_the_title_the_row_took_with_it()
    test_decisions_and_reviews_are_recorded()
    test_an_invite_does_not_log_the_email_address()
    test_one_org_cannot_read_anothers_log()
    test_the_log_filters_and_counts_honestly()
    test_a_page_says_how_long_the_log_really_is()
    test_the_log_is_append_only()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
