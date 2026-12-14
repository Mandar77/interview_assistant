"""
Practice history belongs to the person, on the server, and only to them.
Location: backend/tests/test_practice_history.py

Run: python tests/test_practice_history.py

The defect
----------
A candidate's practice history lived entirely in localStorage. It was scoped
by user id and it worked -- right up until they cleared site data, opened the
site on a different machine, or used another browser, at which point all of it
was gone with nothing to restore it from and no sign anything had been lost.
It also made an account close to worthless for a candidate: signing in bought
them a history that behaved exactly like not signing in.

What is actually worth testing here
-----------------------------------
Moving storage to a server introduces three failure modes the browser version
could not have, and they are the ones below:

* **Someone else's history.** Rows are keyed `{user_id}:{session_id}`, so two
  people whose session ids collide must not see each other's practice runs.
* **Scrambled order.** Rows are ordered by a timestamp STRING, and the browser
  sent whatever `new Date().toISOString()` gave it. A mix of offsets sorts
  lexicographically in an order that has nothing to do with time.
* **Quiet loss on import.** Carrying a browser bucket up to the server has to
  survive the legacy records in it, and has to say what it could not take
  rather than reporting a clean number.

Plus the invariant this codebase keeps having to restate: an engine that was
not assessed is null, never zero. Zero is a real and bad score.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.INFO)

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
from services.practice_service.routes import (  # noqa: E402
    MAX_IMPORT_ROWS,
    MAX_SESSIONS_PER_USER,
)
from suite_guard import note_caller, report_unrun  # noqa: E402

client = TestClient(appmod.app)

PASSWORD = "correct-horse-battery-staple"
RUN = uuid.uuid4().hex[:8]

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


_signups = 0


def signup(label):
    """A fresh candidate, each from its own apparent IP.

    Signup is rate limited to five per fifteen minutes per client, and the
    limiter keys on X-Forwarded-For when it is present. Giving each account a
    distinct one keeps every test in this file independent without turning the
    limiter off, which would stop it being exercised at all.
    """
    global _signups
    _signups += 1
    r = client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"{label}-{RUN}@practice.example.com",
            "username": f"{label}{RUN}",
            "password": PASSWORD,
            "role": "candidate",
        },
        headers={"X-Forwarded-For": f"203.0.113.{_signups}"},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def user_id(tok):
    r = client.get("/api/v1/auth/me", headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def stored_rows(tok):
    """What is actually in the collection for this user.

    The list endpoint slices to the cap on read, so it shows fifty whether or
    not anything was ever pruned. Only the store can answer whether the data
    is growing without bound.
    """
    import asyncio

    from db import get_repository

    return asyncio.run(
        get_repository().find("practice_sessions", where={"user_id": user_id(tok)})
    )


def session(session_id, date, *, scores=None, qtype="technical", count=3):
    return {
        "session_id": session_id,
        "date": date,
        "interview_type": qtype,
        "engine_scores": scores if scores is not None else {"technical": 70.0},
        "questions_count": count,
    }


def save(tok, body):
    return client.post("/api/v1/practice/sessions", json=body, headers=auth(tok))


def listing(tok):
    r = client.get("/api/v1/practice/sessions", headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()["sessions"]


# ===========================================================================
# It stores and returns what was given
# ===========================================================================

def test_a_saved_session_comes_back():
    tok = signup("basic")
    body = session("s-1", "2026-12-01T10:00:00Z",
                   scores={"technical": 71.5, "language": 64.0}, count=5)
    r = save(tok, body)
    check("saving a session succeeds", r.status_code == 200, r.text)

    got = listing(tok)
    check("exactly one session comes back", len(got) == 1, str(len(got)))
    if got:
        s = got[0]
        check("the session id round-trips", s["session_id"] == "s-1", repr(s))
        check("the scores round-trip", s["engine_scores"] == {"technical": 71.5, "language": 64.0},
              repr(s["engine_scores"]))
        check("the question count round-trips", s["questions_count"] == 5, repr(s))
        check("the server does not leak the owning user id", "user_id" not in s, repr(s))


def test_saving_the_same_session_twice_does_not_duplicate():
    """The results page re-runs its effect; a retried save must not make a
    second copy of one interview."""
    tok = signup("upsert")
    body = session("s-same", "2026-12-01T10:00:00Z", scores={"technical": 50.0})
    save(tok, body)
    body["engine_scores"] = {"technical": 80.0}
    save(tok, body)

    got = listing(tok)
    check("one interview is one row", len(got) == 1, str(len(got)))
    if got:
        check("the later save wins", got[0]["engine_scores"] == {"technical": 80.0},
              repr(got[0]["engine_scores"]))


# ===========================================================================
# It is nobody else's
# ===========================================================================

def test_two_people_with_the_same_session_id_stay_separate():
    a = signup("owner-a")
    b = signup("owner-b")
    save(a, session("collision", "2026-12-01T10:00:00Z", scores={"technical": 10.0}))
    save(b, session("collision", "2026-12-02T10:00:00Z", scores={"technical": 90.0}))

    mine = listing(a)
    theirs = listing(b)
    check("each person has exactly their own one session",
          len(mine) == 1 and len(theirs) == 1, f"{len(mine)} / {len(theirs)}")
    check("A sees A's score, not B's",
          mine and mine[0]["engine_scores"] == {"technical": 10.0}, repr(mine))
    check("B sees B's score, not A's",
          theirs and theirs[0]["engine_scores"] == {"technical": 90.0}, repr(theirs))


def test_history_requires_signing_in():
    r = client.get("/api/v1/practice/sessions")
    check("listing without a token is refused", r.status_code in (401, 403), str(r.status_code))
    r = client.post("/api/v1/practice/sessions",
                    json=session("s-anon", "2026-12-01T10:00:00Z"))
    check("saving without a token is refused", r.status_code in (401, 403), str(r.status_code))


# ===========================================================================
# Order, which is the one the browser could not get wrong
# ===========================================================================

def test_mixed_timezone_offsets_still_sort_by_real_time():
    """Rows order by a timestamp string.

    '2026-12-13T10:00:00+05:00' is 05:00 UTC and sorts AFTER
    '2026-12-13T06:00:00Z' lexicographically, while being an hour earlier.
    Without normalising to UTC on write, a candidate who travelled would see
    their history shuffled.
    """
    tok = signup("tz")
    save(tok, session("tz-earlier", "2026-12-13T10:00:00+05:00"))  # 05:00Z
    save(tok, session("tz-later", "2026-12-13T06:00:00Z"))         # 06:00Z

    got = listing(tok)
    order = [s["session_id"] for s in got]
    check("the genuinely later session is listed first",
          order[:2] == ["tz-later", "tz-earlier"], repr(order))
    check("stored dates are normalised to UTC",
          all(s["date"].endswith("+00:00") for s in got), repr([s["date"] for s in got]))


def test_an_unreadable_date_is_refused_rather_than_guessed():
    tok = signup("baddate")
    r = save(tok, session("s-bad", "last Tuesday"))
    check("a save with an unreadable date is refused", r.status_code == 422, str(r.status_code))
    check("the refusal names the date", "last Tuesday" in r.text, r.text[:200])
    check("nothing was stored", listing(tok) == [], repr(listing(tok)))


# ===========================================================================
# Scores: unmeasured is not zero
# ===========================================================================

def test_an_unassessed_engine_stays_null():
    tok = signup("nulls")
    save(tok, session("s-null", "2026-12-01T10:00:00Z",
                      scores={"technical": 62.0, "body_language": None}))
    got = listing(tok)
    scores = got[0]["engine_scores"] if got else {}
    check("an unassessed engine is null, not 0",
          scores.get("body_language", "missing") is None, repr(scores))
    check("the assessed engine is untouched", scores.get("technical") == 62.0, repr(scores))


def test_out_of_range_scores_are_clamped_not_dropped():
    tok = signup("clamp")
    save(tok, session("s-clamp", "2026-12-01T10:00:00Z",
                      scores={"high": 1000.0, "low": -50.0, "ok": 55.0}))
    got = listing(tok)
    scores = got[0]["engine_scores"] if got else {}
    check("an impossible high score becomes 100", scores.get("high") == 100.0, repr(scores))
    check("a negative score becomes 0", scores.get("low") == 0.0, repr(scores))
    check("a valid score is left alone", scores.get("ok") == 55.0, repr(scores))


# ===========================================================================
# The cap, which is also the retention policy
# ===========================================================================

def test_the_oldest_sessions_fall_off_the_end():
    tok = signup("cap")
    # One more than the cap, oldest first, so the first one saved is the one
    # that should be gone.
    crossing = None
    for i in range(MAX_SESSIONS_PER_USER + 1):
        day = f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}T00:00:00Z"
        crossing = save(tok, session(f"cap-{i:03d}", day))

    got = listing(tok)
    ids = {s["session_id"] for s in got}
    check(f"no more than {MAX_SESSIONS_PER_USER} are listed",
          len(got) == MAX_SESSIONS_PER_USER, str(len(got)))

    # The real assertion. list_my_sessions slices to the cap on read, so it
    # reports fifty whether or not a single row was ever pruned -- an earlier
    # version of this test could not tell the difference, and a server quietly
    # accumulating rows forever would have passed it.
    rows = stored_rows(tok)
    check(f"no more than {MAX_SESSIONS_PER_USER} are actually stored",
          len(rows) == MAX_SESSIONS_PER_USER,
          f"{len(rows)} rows are in the collection")
    check("the oldest one was the one dropped", "cap-000" not in ids,
          "cap-000 survived")
    check("the newest one was kept",
          f"cap-{MAX_SESSIONS_PER_USER:03d}" in ids,
          f"cap-{MAX_SESSIONS_PER_USER:03d} is missing")
    check("the save that crossed the cap said it pruned",
          crossing.json().get("pruned") == 1, repr(crossing.json()))
    # 50, pinned. Asserting only against the constant would pass just as
    # happily if the cap were raised to a million.
    check("the cap is fifty", MAX_SESSIONS_PER_USER == 50, str(MAX_SESSIONS_PER_USER))


# ===========================================================================
# Import, which is how anyone's existing history survives this change
# ===========================================================================

def test_import_carries_a_browser_bucket_up():
    tok = signup("import")
    payload = {"sessions": [
        session("imp-1", "2026-11-01T10:00:00Z", scores={"technical": 40.0}),
        session("imp-2", "2026-11-02T10:00:00Z", scores={"technical": 50.0}),
    ]}
    r = client.post("/api/v1/practice/sessions/import", json=payload, headers=auth(tok))
    check("import succeeds", r.status_code == 200, r.text)
    body = r.json() if r.status_code == 200 else {}
    check("it reports both as imported", body.get("imported") == 2, repr(body))
    check("it skipped nothing", body.get("skipped") == [], repr(body))
    check("both are readable afterwards", len(listing(tok)) == 2, str(len(listing(tok))))


def test_import_names_what_it_could_not_take():
    """A legacy bucket holds records from older schema versions. One bad row
    must not throw the rest away, and the count must not quietly include it."""
    tok = signup("importbad")
    payload = {"sessions": [
        session("ok-1", "2026-11-01T10:00:00Z"),
        session("broken", "not a date at all"),
        session("ok-2", "2026-11-02T10:00:00Z"),
    ]}
    r = client.post("/api/v1/practice/sessions/import", json=payload, headers=auth(tok))
    body = r.json() if r.status_code == 200 else {}
    check("the good rows still arrived", body.get("imported") == 2, repr(body))
    check("the bad row is reported, not silently dropped",
          len(body.get("skipped") or []) == 1, repr(body.get("skipped")))
    skipped = (body.get("skipped") or [{}])[0]
    check("the report names which session it was",
          skipped.get("session_id") == "broken", repr(skipped))
    check("the report says why", "date" in (skipped.get("reason") or ""), repr(skipped))
    check("only the good rows are stored", len(listing(tok)) == 2, str(len(listing(tok))))


def test_importing_twice_does_not_double_the_history():
    tok = signup("importtwice")
    payload = {"sessions": [session("dup-1", "2026-11-01T10:00:00Z")]}
    client.post("/api/v1/practice/sessions/import", json=payload, headers=auth(tok))
    client.post("/api/v1/practice/sessions/import", json=payload, headers=auth(tok))
    check("a repeated import is idempotent", len(listing(tok)) == 1, str(len(listing(tok))))


def test_an_oversized_import_is_refused():
    tok = signup("importbig")
    payload = {"sessions": [
        session(f"big-{i}", "2026-11-01T10:00:00Z") for i in range(MAX_IMPORT_ROWS + 1)
    ]}
    r = client.post("/api/v1/practice/sessions/import", json=payload, headers=auth(tok))
    check("an import past the cap is refused", r.status_code == 422, str(r.status_code))
    check("nothing from it was stored", listing(tok) == [], str(len(listing(tok))))


# ===========================================================================
# It is personal data, so the data-rights routes have to know about it
# ===========================================================================

def test_practice_history_is_in_the_data_export():
    """Creating a new store of personal data that the export does not know
    about would mean a person cannot get a copy of it (GDPR Art. 15)."""
    tok = signup("export")
    save(tok, session("exp-1", "2026-11-01T10:00:00Z", scores={"technical": 33.0}))

    r = client.get("/api/v1/auth/me/export", headers=auth(tok))
    check("the export succeeds", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    blob = str(body)
    check("the export contains the practice session", "exp-1" in blob,
          "practice_sessions missing from the export")


def test_deleting_the_account_takes_the_history_with_it():
    """And Art. 17: erasure has to reach it too."""
    tok = signup("erase")
    # Run-scoped, because the check below queries the collection by session_id
    # across all users rather than through the per-user endpoint. The JSON
    # store persists between runs, and a mutation test that disabled this very
    # deletion once left an "era-1" row behind -- which then failed this test
    # for a reason that had nothing to do with the code under it.
    sid = f"era-{RUN}"
    save(tok, session(sid, "2026-11-01T10:00:00Z"))
    check("the session exists before deletion", len(listing(tok)) == 1)

    r = client.delete("/api/v1/auth/me", headers=auth(tok))
    check("the account deletes", r.status_code == 200, r.text[:200])
    counts = (r.json() or {}).get("deleted", {}) if r.status_code == 200 else {}
    check("the response accounts for the practice session",
          counts.get("practice_sessions") == 1, repr(counts))

    from db import get_repository
    import asyncio
    left = asyncio.run(get_repository().find("practice_sessions",
                                             where={"session_id": sid}))
    check("no practice row survives the deletion", left == [], repr(left))


if __name__ == "__main__":
    print("=" * 62)
    print("PRACTICE HISTORY -- on the server, and only yours")
    print("=" * 62)

    test_a_saved_session_comes_back()
    test_saving_the_same_session_twice_does_not_duplicate()
    test_two_people_with_the_same_session_id_stay_separate()
    test_history_requires_signing_in()
    test_mixed_timezone_offsets_still_sort_by_real_time()
    test_an_unreadable_date_is_refused_rather_than_guessed()
    test_an_unassessed_engine_stays_null()
    test_out_of_range_scores_are_clamped_not_dropped()
    test_the_oldest_sessions_fall_off_the_end()
    test_import_carries_a_browser_bucket_up()
    test_import_names_what_it_could_not_take()
    test_importing_twice_does_not_double_the_history()
    test_an_oversized_import_is_refused()
    test_practice_history_is_in_the_data_export()
    test_deleting_the_account_takes_the_history_with_it()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
