"""
A candidate can see the interview that was booked for them.
Location: backend/tests/test_candidate_schedule.py

Run: python tests/test_candidate_schedule.py

The defect
----------
`InterviewSlot` has carried a start time, an interviewer and a meeting link
since it was written, and `GET /scheduler/slots` requires an employer. So an
employer scheduled a live interview, the service generated a meeting link,
and the person expected to join the call had no way to see when it was, who
it was with, or how to join. The notification email is optional and off by
default, which frequently left nobody told at all.

This is what gave `live_interview` a meaning as a question type: not a new
scheduling system, but the candidate's view of the one that already exists.

What is worth asserting
-----------------------
Scoping, mostly. The list is keyed by username rather than by org -- a
candidate has no org -- so the obvious failure is one candidate seeing
another's interview, including the join link. And a cancelled slot has to
come back rather than silently vanish: "that is no longer happening" is
information somebody needs before they keep an afternoon free.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.INFO)

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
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


_ips = 0


def signup(label, role="candidate", org=None):
    global _ips
    _ips += 1
    body = {
        "email": f"{label}-{RUN}@sched.example.com",
        "username": f"{label}{RUN}",
        "password": PASSWORD,
        "role": role,
    }
    if org:
        body["organization_name"] = org
    r = client.post("/api/v1/auth/signup", json=body,
                    headers={"X-Forwarded-For": f"198.51.100.{100 + _ips}"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"], body["username"]


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def book(emp, username, start="2027-01-04T10:00:00+00:00"):
    r = client.post("/api/v1/scheduler/slots", headers=auth(emp), json={
        "candidate_username": username,
        "start_time": start,
        "end_time": "2027-01-04T11:00:00+00:00",
        "interviewer": "Dana",
    })
    assert r.status_code == 200, r.text
    return r.json()


def my_slots(tok):
    r = client.get("/api/v1/scheduler/my-slots", headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()


# ===========================================================================

def test_a_candidate_sees_the_interview_booked_for_them():
    emp, _ = signup("emp-s", role="employer_admin", org=f"Org Sched {RUN}")
    cand, username = signup("cand-s")
    slot = book(emp, username)

    rows = my_slots(cand)
    check("the candidate sees exactly their one interview", len(rows) == 1, str(len(rows)))
    if rows:
        check("with the time the employer chose",
              rows[0]["start_time"] == slot["start_time"], repr(rows[0]["start_time"]))
        check("the interviewer's name", rows[0]["interviewer"] == "Dana",
              repr(rows[0].get("interviewer")))
        # The whole point: the link was generated and never shown to them.
        check("and the link they are expected to join",
              bool(rows[0].get("meeting_link")), repr(rows[0].get("meeting_link")))


def test_one_candidate_cannot_see_anothers_interview():
    """The list is keyed by username, so this is the failure that matters --
    and it would hand over a working join link."""
    emp, _ = signup("emp-t", role="employer_admin", org=f"Org Sched T {RUN}")
    _, theirs = signup("cand-t1")
    other, _ = signup("cand-t2")
    book(emp, theirs)

    rows = my_slots(other)
    check("another candidate sees nothing", rows == [], repr(rows))


def test_a_cancelled_interview_is_still_reported():
    """Not the same as never having been booked. Someone is deciding whether
    to keep an afternoon free."""
    emp, _ = signup("emp-u", role="employer_admin", org=f"Org Sched U {RUN}")
    cand, username = signup("cand-u")
    slot = book(emp, username)

    r = client.delete(f"/api/v1/scheduler/slots/{slot['id']}", headers=auth(emp))
    check("the employer can cancel it", r.status_code == 200, r.text[:120])

    rows = my_slots(cand)
    check("the candidate still sees the row", len(rows) == 1, str(len(rows)))
    check("marked cancelled rather than missing",
          rows and rows[0]["status"] == "cancelled", repr(rows[0]["status"] if rows else None))


def test_the_schedule_requires_signing_in():
    r = client.get("/api/v1/scheduler/my-slots")
    check("an anonymous request is refused", r.status_code in (401, 403),
          str(r.status_code))


def test_slots_come_back_in_time_order():
    emp, _ = signup("emp-v", role="employer_admin", org=f"Org Sched V {RUN}")
    cand, username = signup("cand-v")
    book(emp, username, start="2027-03-01T09:00:00+00:00")
    book(emp, username, start="2027-02-01T09:00:00+00:00")

    rows = my_slots(cand)
    starts = [r["start_time"] for r in rows]
    check("the soonest interview is first", starts == sorted(starts), repr(starts))


if __name__ == "__main__":
    print("=" * 62)
    print("CANDIDATE SCHEDULE -- they can see the interview booked for them")
    print("=" * 62)

    test_a_candidate_sees_the_interview_booked_for_them()
    test_one_candidate_cannot_see_anothers_interview()
    test_a_cancelled_interview_is_still_reported()
    test_the_schedule_requires_signing_in()
    test_slots_come_back_in_time_order()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
