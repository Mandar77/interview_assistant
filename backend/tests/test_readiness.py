"""
/readyz tells the truth about the database.
Location: backend/tests/test_readiness.py

Run: python tests/test_readiness.py

The defect
----------
Constructing a `SqlRepository` makes no network call -- it only checks that a
URL and a key were set. So an instance pointed at a Supabase project where
`schema.sql` had never been run, or handed the `anon` key instead of
`service_role`, reported:

    {"status": "ready", "checks": {"repository": "ok (SqlRepository)"}}

...and then failed every single request. `SqlRepository.healthcheck()` was
written for exactly this, its docstring said "used by readiness rather than
by request paths", and nothing had ever called it.

Render's own probe does not cover the gap either: `healthCheckPath` points at
/api/v1/evaluation/health, which checks the LLM. So a dead database kept the
instance in rotation behind a green health check.

Why the probe is cached
-----------------------
/readyz is unauthenticated and exempt from rate limiting, deliberately -- a
limiter that 429s the readiness probe teaches the platform to drain a healthy
instance. An unguarded outbound call from here would therefore be a lever
anybody can pull: hammer /readyz, and this process hammers Supabase. One
probe per interval however many requests arrive.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402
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


class FakeSql:
    """Stands in for SqlRepository: constructed fine, may not answer."""

    def __init__(self, healthy: bool):
        self._healthy = healthy
        self.probes = 0

    async def healthcheck(self) -> bool:
        self.probes += 1
        return self._healthy


class FakeJson:
    """A repository with no healthcheck, like JsonRepository."""


def readyz(repo):
    """Call /readyz with this repository, on a clean probe cache."""
    app_module._last_probe = None
    original = app_module.get_repository
    app_module.get_repository = lambda: repo
    try:
        with TestClient(app_module.app) as client:
            r = client.get("/readyz")
            return r.status_code, r.json()
    finally:
        app_module.get_repository = original


def test_a_database_that_does_not_answer_is_not_ready():
    status, body = readyz(FakeSql(healthy=False))
    # The whole point. This used to be 200 "ok (SqlRepository)".
    check("the instance reports not ready", status == 503, str(status))
    check("and says so in the body", body["status"] == "not_ready", str(body))


def test_the_failure_names_what_to_check():
    _, body = readyz(FakeSql(healthy=False))
    detail = body["checks"]["repository"]
    # Whoever reads this has no logs in front of them, and the three ways it
    # goes wrong need three different fixes.
    for expected in ("SUPABASE_URL", "SUPABASE_KEY", "service_role", "schema.sql"):
        check(f"the message names {expected}", expected in detail, detail)


def test_a_database_that_answers_is_ready():
    status, body = readyz(FakeSql(healthy=True))
    check("the instance reports ready", status == 200, str(status))
    check("and names the backend", "FakeSql" in body["checks"]["repository"],
          body["checks"]["repository"])


def test_the_probe_actually_happens():
    repo = FakeSql(healthy=True)
    app_module._last_probe = None
    original = app_module.get_repository
    app_module.get_repository = lambda: repo
    try:
        with TestClient(app_module.app) as client:
            client.get("/readyz")
    finally:
        app_module.get_repository = original
    # Constructing the repository proves nothing; only a round trip does.
    check("readiness asked the database", repo.probes == 1, str(repo.probes))


def test_the_probe_is_cached():
    repo = FakeSql(healthy=True)
    app_module._last_probe = None
    original = app_module.get_repository
    app_module.get_repository = lambda: repo
    try:
        with TestClient(app_module.app) as client:
            for _ in range(25):
                client.get("/readyz")
    finally:
        app_module.get_repository = original
    # /readyz is unauthenticated and rate-limit exempt. Without the cache,
    # 25 requests would be 25 outbound calls to somebody else's free tier.
    check("25 readiness requests cost one probe", repo.probes == 1, str(repo.probes))


def test_a_repository_with_no_probe_is_taken_at_its_word():
    status, body = readyz(FakeJson())
    # JsonRepository writes to local disk; if that is broken the process has
    # already failed in louder ways.
    check("a probe-less backend is ready", status == 200, str(status))
    check("and is named", "FakeJson" in body["checks"]["repository"],
          body["checks"]["repository"])


def test_the_llm_is_still_not_probed():
    _, body = readyz(FakeSql(healthy=True))
    # Draining an instance because a third party is rate-limiting us would
    # turn their problem into our outage.
    check("the LLM is reported, not probed",
          "not probed" in body["checks"]["llm_provider"],
          body["checks"]["llm_provider"])


if __name__ == "__main__":
    print("=" * 62)
    print("READINESS -- does /readyz know the database is there")
    print("=" * 62)

    test_a_database_that_does_not_answer_is_not_ready()
    test_the_failure_names_what_to_check()
    test_a_database_that_answers_is_ready()
    test_the_probe_actually_happens()
    test_the_probe_is_cached()
    test_a_repository_with_no_probe_is_taken_at_its_word()
    test_the_llm_is_still_not_probed()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
