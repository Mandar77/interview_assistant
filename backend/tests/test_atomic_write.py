"""
A write that cannot be saved must not look saved.
Location: backend/tests/test_atomic_write.py

Run: python tests/test_atomic_write.py

The defect
----------
`JsonRepository._flush` ended in:

    os.replace(tmp, path)  # atomic on POSIX & Windows

Atomic, yes. Always permitted, no. On Windows the rename raises
PermissionError (WinError 5) whenever another process holds the destination
open without FILE_SHARE_DELETE, which antivirus scanners and file-sync
clients do briefly and routinely. A browser-test run threw exactly that from
this line, on a checkout inside a synced folder.

Why it is worth more than a comment fix: by the time _flush runs, the write
is already in the in-memory cache. An exception here leaves the process
believing it saved something it did not, and the JSON backend is the
self-hosted tier's real storage, not a test fixture.

The contention lasts milliseconds, so a bounded retry resolves it. What this
suite pins down is the part that is easy to get wrong in the other direction:
after the retries are exhausted the error must propagate. A quiet failure
here is a lost write that nobody finds until someone goes looking for a row
that was never there.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.ERROR)

import asyncio  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import db.repository as repo_mod  # noqa: E402
from db.repository import JsonRepository, _replace_atomically  # noqa: E402
from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  PASS  {name}")
    else:
        _failed += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def run(coro):
    return asyncio.run(coro)


class FlakyReplace:
    """os.replace that refuses `fail_times` times, then works."""

    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.calls = 0
        self._real = os.replace

    def __call__(self, src, dst):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise PermissionError(5, "Access is denied")
        return self._real(src, dst)


def test_a_write_survives_transient_contention():
    """Four refusals then success: the row is saved and nothing is raised."""
    tmpdir = tempfile.mkdtemp(prefix="atomic-")
    flaky = FlakyReplace(fail_times=4)
    original = os.replace
    os.replace = flaky
    try:
        repo = JsonRepository(Path(tmpdir))
        run(repo.insert("widgets", {"id": "w1", "name": "kept"}))
    except Exception as exc:  # noqa: BLE001
        check("a write survives four refusals", False, f"{type(exc).__name__}: {exc}")
        os.replace = original
        shutil.rmtree(tmpdir, ignore_errors=True)
        return
    finally:
        os.replace = original

    check("a write survives four refusals", True)
    check("it retried rather than succeeding first time", flaky.calls == 5, str(flaky.calls))

    on_disk = json.loads((Path(tmpdir) / "widgets.json").read_text(encoding="utf-8"))
    check("and the row is actually on disk",
          any(r.get("id") == "w1" for r in on_disk.values()
              if isinstance(r, dict)) or "w1" in json.dumps(on_disk),
          json.dumps(on_disk)[:120])
    shutil.rmtree(tmpdir, ignore_errors=True)


def test_a_write_that_cannot_be_saved_raises():
    """The half that matters. Swallowing this loses the row silently."""
    tmpdir = tempfile.mkdtemp(prefix="atomic-")
    never = FlakyReplace(fail_times=99)
    original = os.replace
    os.replace = never
    raised = None
    try:
        repo = JsonRepository(Path(tmpdir))
        run(repo.insert("widgets", {"id": "w2", "name": "lost"}))
    except PermissionError as exc:
        raised = exc
    except Exception as exc:  # noqa: BLE001
        raised = exc
    finally:
        os.replace = original

    check("an unsaveable write raises rather than returning quietly",
          isinstance(raised, PermissionError), repr(raised))
    check("it gave up after the configured number of attempts",
          never.calls == repo_mod._REPLACE_ATTEMPTS,
          f"{never.calls} calls, cap is {repo_mod._REPLACE_ATTEMPTS}")
    # 5, pinned. Asserting only against the constant would pass just as
    # happily if someone set it to 1 and reintroduced the original bug.
    check("the cap is five attempts", repo_mod._REPLACE_ATTEMPTS == 5,
          str(repo_mod._REPLACE_ATTEMPTS))
    shutil.rmtree(tmpdir, ignore_errors=True)


def test_the_ordinary_case_does_not_retry_or_sleep():
    """A retry loop that runs on the happy path is a slow write on every call.

    Counting sleeps rather than timing the call. An earlier version asserted
    only the rename count, which left the name over-claiming: moving the
    backoff above the rename -- so every uncontended write waits -- kept it
    green. Wall-clock would catch that only with a bound too tight to be
    reliable; the sleep itself is the thing, so count it.
    """
    tmpdir = tempfile.mkdtemp(prefix="atomic-")
    counter = FlakyReplace(fail_times=0)

    class CountingClock:
        def __init__(self):
            self.sleeps = 0

        def sleep(self, _seconds):
            self.sleeps += 1

    clock = CountingClock()
    original_replace, original_time = os.replace, repo_mod.time
    os.replace = counter
    repo_mod.time = clock
    try:
        repo = JsonRepository(Path(tmpdir))
        run(repo.insert("widgets", {"id": "w3"}))
    finally:
        os.replace = original_replace
        repo_mod.time = original_time

    check("an uncontended write renames exactly once", counter.calls == 1, str(counter.calls))
    check("and never waits", clock.sleeps == 0, f"{clock.sleeps} sleeps")
    shutil.rmtree(tmpdir, ignore_errors=True)


def test_other_errors_are_not_retried():
    """Only the contention case is transient. Retrying a missing directory
    five times turns one clear failure into a slow, identical one."""
    tmpdir = tempfile.mkdtemp(prefix="atomic-")
    calls = {"n": 0}

    def boom(src, dst):
        calls["n"] += 1
        raise OSError(2, "No such file or directory")

    original = os.replace
    os.replace = boom
    raised = None
    try:
        _replace_atomically(Path(tmpdir) / "a.tmp", Path(tmpdir) / "a.json")
    except OSError as exc:
        raised = exc
    finally:
        os.replace = original

    check("a non-permission error propagates", isinstance(raised, OSError), repr(raised))
    check("and is not retried", calls["n"] == 1, f"{calls['n']} attempts")
    shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    print("=" * 62)
    print("ATOMIC WRITE -- a lost write must not look like a saved one")
    print("=" * 62)

    test_a_write_survives_transient_contention()
    test_a_write_that_cannot_be_saved_raises()
    test_the_ordinary_case_does_not_retry_or_sleep()
    test_other_errors_are_not_retried()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
