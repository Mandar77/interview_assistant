"""
Deleting data once keeping it stops being justified.
Location: backend/tests/test_retention.py

Run: python tests/test_retention.py

Why this exists now
-------------------
Until Supabase was switched on (13 Dec 2026), platform data lived on Render's
ephemeral disk and vanished on every redeploy -- a terrible durability story
and an accidentally excellent retention one. Now a candidate's submitted
code, their spoken defence transcript, every proctoring event recorded about
them and every assistant turn they typed are kept for ever by default.

What is asserted here is mostly the refusal to delete
-----------------------------------------------------
**Nothing happens unless configured.** No default window, because a default
decides somebody's retention policy for them and they find out by losing an
employer's hiring record.

**Nothing in flight is touched.** An attempt nobody has decided on is still
open work however old, and is held by a separate, longer grace window. An
attempt never submitted has no age at all.

**Dependents go with the parent.** A deleted attempt otherwise leaves
proctoring events, assistant turns and reviews keyed to an id that resolves
to nothing -- rows nobody can reach, export, or ever delete again. Orphans
are the same leak somewhere quieter.

**The destructive path is asked for in words.** The endpoint is a dry run
unless told otherwise, because it is reachable by a cron somebody configured
once and has not thought about since.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

import db.repository as repo_mod  # noqa: E402
from db import retention as R  # noqa: E402
from db import get_repository  # noqa: E402
from config.settings import settings  # noqa: E402
from services.proctoring_service import routes as workspace  # noqa: E402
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


NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)

#: The retention sweep is GLOBAL -- it walks every attempt in the store, not
#: one org's. Run against the shared development data it picks up whatever
#: every other suite left behind, and the batch fills with other people's
#: rows before reaching this file's. So these get their own store.
#:
#: Found the hard way: the first run selected fifty unrelated attempts the
#: cohort and insights suites had seeded with 2026-02-01 timestamps.
_TMP: str = ""


def isolate_store() -> None:
    global _TMP
    _TMP = tempfile.mkdtemp(prefix="retention-")
    repo_mod.PLATFORM_DIR = Path(_TMP)
    repo_mod._repository = None


def release_store(original) -> None:
    repo_mod.PLATFORM_DIR = original
    repo_mod._repository = None
    shutil.rmtree(_TMP, ignore_errors=True)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")


# =============================================================================
# The policy
# =============================================================================

def test_nothing_ages_out_until_somebody_says_so():
    empty = R.Policy()
    check("an unconfigured policy is not configured", empty.configured is False)
    check("and sets no window for attempts", empty.window_for("attempts") is None)
    check("nor for the audit log", empty.window_for("audit_log") is None)
    # A default would decide somebody's retention policy for them.
    check("the shipped settings configure nothing",
          R.Policy(
              attempts_days=settings.retention_attempts_days,
              audit_days=settings.retention_audit_days,
              invites_days=settings.retention_invites_days,
          ).configured is False,
          "a default window would delete an employer's records by surprise")


def test_a_zero_or_negative_window_is_not_a_window():
    # Reading "0 days" as "delete everything immediately" is the single worst
    # interpretation available, so it means unset instead.
    check("zero days means unset", R.Policy(attempts_days=0).window_for("attempts") is None)
    check("a negative window means unset",
          R.Policy(attempts_days=-30).window_for("attempts") is None)
    check("and neither counts as configured",
          R.Policy(attempts_days=0, audit_days=-1).configured is False)


def test_an_unparseable_timestamp_is_never_aged():
    for value in ("", None, "not a date", 12345, "2026-13-45"):
        check(f"{value!r} yields no age", R.age_days(value, now=NOW) is None)
    check("a real one does", round(R.age_days(ago(10), now=NOW)) == 10)


def test_an_unknown_collection_is_never_swept():
    verdict = R.plan_row("users", {"id": "u1", "at": ago(9999)},
                         policy=R.Policy(audit_days=1), now=NOW)
    # The list of sweepable collections is allow-list shaped on purpose.
    check("a collection with no clock is kept", verdict.delete is False, verdict.reason)


# =============================================================================
# Attempts
# =============================================================================

def policy(**kw):
    return R.Policy(**{"attempts_days": 30, "undecided_grace_days": 180, **kw})


def test_an_attempt_still_in_progress_has_no_age():
    verdict = R.plan_attempt({"id": "a", "submitted_at": None},
                             policy=policy(), decided=True, now=NOW)
    check("an unsubmitted attempt is kept", verdict.delete is False, verdict.reason)
    check("and the reason says why", "no age" in verdict.reason, verdict.reason)


def test_a_decided_attempt_ages_from_submission():
    fresh = R.plan_attempt({"id": "a", "submitted_at": ago(10)},
                           policy=policy(), decided=True, now=NOW)
    old = R.plan_attempt({"id": "b", "submitted_at": ago(40)},
                         policy=policy(), decided=True, now=NOW)
    check("inside the window it is kept", fresh.delete is False, fresh.reason)
    check("past the window it is due", old.delete is True, old.reason)
    check("and the reason carries both numbers",
          "40" in old.reason and "30" in old.reason, old.reason)


def test_an_undecided_attempt_is_held_by_the_longer_window():
    # 40 days old: past the 30-day window, inside the 180-day grace. Somebody
    # has not got to this candidate yet, and a short retention window must
    # not delete them out from under the reviewer.
    verdict = R.plan_attempt({"id": "a", "submitted_at": ago(40)},
                             policy=policy(), decided=False, now=NOW)
    check("an undecided attempt past the window is still kept",
          verdict.delete is False, verdict.reason)
    check("and the reason names the grace window",
          "grace" in verdict.reason, verdict.reason)

    ancient = R.plan_attempt({"id": "b", "submitted_at": ago(200)},
                             policy=policy(), decided=False, now=NOW)
    check("but not for ever", ancient.delete is True, ancient.reason)


def test_the_grace_window_cannot_be_shortened_by_the_attempts_window():
    # Even with a one-day retention window, an undecided attempt gets the
    # full grace period. The two are not a min().
    verdict = R.plan_attempt({"id": "a", "submitted_at": ago(90)},
                             policy=policy(attempts_days=1), decided=False, now=NOW)
    check("a tiny window does not shorten the grace", verdict.delete is False,
          verdict.reason)


def test_no_window_means_no_attempt_is_ever_due():
    verdict = R.plan_attempt({"id": "a", "submitted_at": ago(9999)},
                             policy=R.Policy(), decided=True, now=NOW)
    check("an ancient decided attempt is kept when nothing is configured",
          verdict.delete is False, verdict.reason)


# =============================================================================
# Audit entries and invites
# =============================================================================

def test_audit_entries_age_from_when_they_were_written():
    pol = R.Policy(audit_days=90)
    fresh = R.plan_row("audit_log", {"id": "x", "at": ago(10)}, policy=pol, now=NOW)
    old = R.plan_row("audit_log", {"id": "y", "at": ago(120)}, policy=pol, now=NOW)
    check("a recent entry is kept", fresh.delete is False, fresh.reason)
    check("an old one is due", old.delete is True, old.reason)


def test_invites_age_from_creation():
    pol = R.Policy(invites_days=30)
    old = R.plan_row("org_invites", {"id": "i", "created_at": ago(60)},
                     policy=pol, now=NOW)
    check("a long-dead invite is due", old.delete is True, old.reason)


def test_the_summary_reports_what_was_kept_too():
    verdicts = [
        R.Verdict("attempts", "a", True, "due"),
        R.Verdict("attempts", "b", False, "kept"),
        R.Verdict("audit_log", "c", True, "due"),
    ]
    verdicts[0].dependents = [{"collection": "proctoring_events", "id": "e1"}]
    summary = R.summarise(verdicts)
    # A sweep reporting only deletions tells an operator nothing about
    # whether the policy is doing what they meant.
    check("deletions are counted", summary["attempts"]["due"] == 1, str(summary))
    check("and so is everything kept", summary["attempts"]["kept"] == 1, str(summary))
    check("dependents are counted separately",
          summary["attempts"]["dependents"] == 1, str(summary))


def test_the_batch_is_clamped():
    check("a sane number survives", R.clamp_batch(10) == 10)
    check("nonsense falls back to the default", R.clamp_batch("lots") == R.DEFAULT_BATCH)
    check("zero is raised to one", R.clamp_batch(0) == 1)
    # A sweep of ten thousand rows on a 0.1-CPU instance times out halfway
    # and leaves the data in an unknown state.
    check("a huge number is capped", R.clamp_batch(10_000) == R.MAX_BATCH)


# =============================================================================
# Through the real endpoint
# =============================================================================

def _seed(*, submitted_days_ago=400, decided=True, verdict="reject"):
    repo = get_repository()
    tag = uuid.uuid4().hex[:8]
    org, attempt_id = f"org-{tag}", f"att-{tag}"
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": f"ass-{tag}",
        "assignment_id": f"asg-{tag}", "candidate_username": f"dana-{tag}",
        "status": "submitted", "overall_score": 72, "answers": [],
        "proctoring_summary": {}, "submitted_at": ago(submitted_days_ago),
    }))
    asyncio.run(repo.insert("proctoring_events", {
        "id": f"ev-{tag}", "attempt_id": attempt_id, "type": "tab_switch"}))
    asyncio.run(repo.insert("ai_interactions", {
        "id": f"ai-{tag}", "attempt_id": attempt_id, "message": "hello"}))
    asyncio.run(repo.insert("reviews", {
        "id": f"rev-{tag}", "attempt_id": attempt_id, "org_id": org,
        "reviewer_id": "r1", "verdict": "advance"}))
    if decided:
        asyncio.run(repo.insert("decisions", {
            "id": attempt_id, "attempt_id": attempt_id, "org_id": org,
            "verdict": verdict}))
    return tag, attempt_id


def _sweep(**kw):
    return asyncio.run(workspace.enforce_retention(x_cron_secret="test-secret", **kw))


class _Policy:
    """Set retention settings for one test and put them back."""

    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        self.saved["cron"] = settings.cron_secret
        settings.cron_secret = "test-secret"
        for key, value in self.values.items():
            self.saved[key] = getattr(settings, key)
            setattr(settings, key, value)
        return self

    def __exit__(self, *exc):
        settings.cron_secret = self.saved.pop("cron")
        for key, value in self.saved.items():
            setattr(settings, key, value)


def test_the_sweep_refuses_without_a_secret():
    saved = settings.cron_secret
    settings.cron_secret = ""
    try:
        _sweep()
        check("an unconfigured secret refuses the sweep", False, "no error raised")
    except HTTPException as exc:
        # It deletes candidate records. Running openly is not an option.
        check("an unconfigured secret refuses the sweep", exc.status_code == 503,
              f"{exc.status_code}: {exc.detail}")
    finally:
        settings.cron_secret = saved


def test_the_sweep_refuses_a_wrong_secret():
    with _Policy(retention_attempts_days=30):
        try:
            asyncio.run(workspace.enforce_retention(x_cron_secret="wrong"))
            check("a wrong secret is refused", False, "no error raised")
        except HTTPException as exc:
            check("a wrong secret is refused", exc.status_code == 401, str(exc.status_code))


def test_an_unconfigured_policy_does_nothing_at_all():
    _seed()
    with _Policy(retention_attempts_days=None, retention_audit_days=None,
                 retention_invites_days=None):
        result = _sweep(dry_run=False)
    check("the sweep reports it is not configured",
          result["status"] == "not_configured", str(result.get("status")))
    check("and names the variables to set",
          "RETENTION_ATTEMPTS_DAYS" in result["detail"], result["detail"])
    check("and deleted nothing", "deleted" not in result, str(result.keys()))


def test_a_dry_run_deletes_nothing():
    tag, attempt_id = _seed()
    with _Policy(retention_attempts_days=30):
        result = _sweep()
    check("the sweep says it was a dry run", result["status"] == "dry_run", str(result))
    check("it found the old attempt",
          any(v["id"] == attempt_id for v in result["selected"]), str(result["selected"]))
    check("and deleted nothing", result["deleted"] == {"rows": 0, "dependents": 0},
          str(result["deleted"]))
    still = asyncio.run(get_repository().get("attempts", attempt_id))
    check("the attempt is still there", still is not None)


def test_a_dry_run_reports_the_true_blast_radius():
    tag, attempt_id = _seed()
    with _Policy(retention_attempts_days=30):
        result = _sweep()
    selected = next(v for v in result["selected"] if v["id"] == attempt_id)
    collections = {d["collection"] for d in selected["dependents"]}
    # Reporting the parent alone would understate what a real run removes.
    for expected in ("proctoring_events", "ai_interactions", "reviews", "decisions"):
        check(f"{expected} is listed as going with it", expected in collections,
              str(collections))


def test_a_real_sweep_removes_the_attempt_and_its_dependents():
    tag, attempt_id = _seed()
    repo = get_repository()
    with _Policy(retention_attempts_days=30):
        result = _sweep(dry_run=False)

    check("the sweep says it swept", result["status"] == "swept", str(result["status"]))
    check("the attempt is gone", asyncio.run(repo.get("attempts", attempt_id)) is None)
    # Orphans are the same leak somewhere quieter: rows keyed to an id that
    # resolves to nothing, which nobody can reach or ever delete.
    check("its proctoring events are gone",
          asyncio.run(repo.find("proctoring_events", where={"attempt_id": attempt_id})) == [])
    check("its assistant turns are gone",
          asyncio.run(repo.find("ai_interactions", where={"attempt_id": attempt_id})) == [])
    check("its reviews are gone",
          asyncio.run(repo.find("reviews", where={"attempt_id": attempt_id})) == [])
    check("its decision is gone", asyncio.run(repo.get("decisions", attempt_id)) is None)
    check("and the dependents were counted", result["deleted"]["dependents"] >= 4,
          str(result["deleted"]))


def test_an_undecided_attempt_survives_a_real_sweep():
    tag, attempt_id = _seed(submitted_days_ago=90, decided=False)
    with _Policy(retention_attempts_days=30, retention_undecided_grace_days=180):
        _sweep(dry_run=False)
    still = asyncio.run(get_repository().get("attempts", attempt_id))
    # 90 days old, past the 30-day window, inside the 180-day grace. Somebody
    # has not reviewed this candidate yet.
    check("an undecided attempt is not deleted by a short window",
          still is not None, "it was deleted out from under the reviewer")


def test_a_decision_row_saying_pending_is_not_a_decision():
    """A decision row exists, and its verdict is `pending`.

    That is a reviewer who opened the candidate and did not choose -- still
    open work, so the long grace window governs, exactly as if no row
    existed. Treating the row's existence as the signal would delete people
    somebody was in the middle of considering.
    """
    tag, attempt_id = _seed(submitted_days_ago=90, decided=True, verdict="pending")
    with _Policy(retention_attempts_days=30, retention_undecided_grace_days=180):
        result = _sweep()
    selected = [v["id"] for v in result["selected"]]
    check("an explicitly pending attempt is not selected",
          attempt_id not in selected, str(selected))

    with _Policy(retention_attempts_days=30, retention_undecided_grace_days=180):
        _sweep(dry_run=False)
    check("and survives a real sweep",
          asyncio.run(get_repository().get("attempts", attempt_id)) is not None,
          "deleted while somebody was still considering it")


def test_a_recent_attempt_survives_a_real_sweep():
    tag, attempt_id = _seed(submitted_days_ago=5)
    with _Policy(retention_attempts_days=30):
        _sweep(dry_run=False)
    check("a recent attempt is untouched",
          asyncio.run(get_repository().get("attempts", attempt_id)) is not None)


def test_the_sweep_reports_what_is_left_for_the_next_run():
    for _ in range(3):
        _seed()
    with _Policy(retention_attempts_days=30):
        result = _sweep(limit=1)
    check("only one row is selected", len(result["selected"]) == 1, str(len(result["selected"])))
    # So an operator knows to run again rather than assuming one call
    # finished the job.
    check("and the rest are reported as remaining", result["remaining"] >= 2,
          str(result["remaining"]))


if __name__ == "__main__":
    print("=" * 62)
    print("RETENTION -- deleting data once keeping it stops being justified")
    print("=" * 62)

    _original_dir = repo_mod.PLATFORM_DIR
    isolate_store()

    test_nothing_ages_out_until_somebody_says_so()
    test_a_zero_or_negative_window_is_not_a_window()
    test_an_unparseable_timestamp_is_never_aged()
    test_an_unknown_collection_is_never_swept()

    test_an_attempt_still_in_progress_has_no_age()
    test_a_decided_attempt_ages_from_submission()
    test_an_undecided_attempt_is_held_by_the_longer_window()
    test_the_grace_window_cannot_be_shortened_by_the_attempts_window()
    test_no_window_means_no_attempt_is_ever_due()

    test_audit_entries_age_from_when_they_were_written()
    test_invites_age_from_creation()
    test_the_summary_reports_what_was_kept_too()
    test_the_batch_is_clamped()

    test_the_sweep_refuses_without_a_secret()
    test_the_sweep_refuses_a_wrong_secret()
    test_an_unconfigured_policy_does_nothing_at_all()
    test_a_dry_run_deletes_nothing()
    test_a_dry_run_reports_the_true_blast_radius()
    test_a_real_sweep_removes_the_attempt_and_its_dependents()
    test_an_undecided_attempt_survives_a_real_sweep()
    test_a_decision_row_saying_pending_is_not_a_decision()
    test_a_recent_attempt_survives_a_real_sweep()
    test_the_sweep_reports_what_is_left_for_the_next_run()

    release_store(_original_dir)

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
