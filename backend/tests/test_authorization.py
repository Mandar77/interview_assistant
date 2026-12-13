"""
Authorization regression tests.
Location: backend/tests/test_authorization.py

Run: python tests/test_authorization.py

These exist because of a specific bug. `_owned_attempt` read:

    if attempt.get("candidate_user_id") not in (user.id, None):

The `None` in that tuple made an attempt with no recorded owner match *every*
candidate, so any authenticated candidate could read any unowned attempt by
guessing its id. Broken access control is OWASP A01 and the single most common
real-world finding, and no test in the suite asserted that user A cannot reach
user B's data -- so nothing caught it.

Every test here is of the form "a legitimately authenticated user is refused
someone else's record". That is the class of test the original suite lacked:
it had plenty of "does this endpoint work" and none of "does this endpoint
refuse". The distinction matters because an authorization hole never fails a
happy-path test -- it passes one, for the wrong person.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.INFO)

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
from db import get_repository  # noqa: E402

client = TestClient(appmod.app)

PASSWORD = "correct-horse-battery-staple"

# The JSON repository persists between runs, so fixed emails would collide with
# a 409 on the second invocation. A per-run suffix keeps the file reusable and
# the test re-runnable. `.test` is a reserved TLD that email-validator refuses,
# so these use a normal one.
RUN = uuid.uuid4().hex[:8]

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
        print(f"  [FAIL] {name} {detail}")


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def signup(email, username, role="candidate", org=None):
    body = {
        "email": email,
        "username": username,
        "password": PASSWORD,
        "role": role,
    }
    if org:
        body["organization_name"] = org
    r = client.post("/api/v1/auth/signup", json=body)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def main():
    print("\n[AUTHZ] cross-tenant and cross-user access")

    # Two employers in two different organizations, and two candidates.
    emp_a = signup(f"a-{RUN}@orga.example.com", f"empa{RUN}", "employer_admin", f"Org A {RUN}")
    emp_b = signup(f"b-{RUN}@orgb.example.com", f"empb{RUN}", "employer_admin", f"Org B {RUN}")
    cand_1 = signup(f"c1-{RUN}@cand.example.com", f"cand1{RUN}")
    cand_2 = signup(f"c2-{RUN}@cand.example.com", f"cand2{RUN}")

    # Employer A creates an assessment in Org A.
    r = client.post(
        "/api/v1/assessments",
        headers=auth(emp_a),
        json={"title": "A's assessment", "role_title": "Engineer"},
    )
    check("employer A creates assessment", r.status_code == 200, r.text)
    aid = r.json()["id"]

    # --- Cross-tenant reads -------------------------------------------------
    r = client.get(f"/api/v1/assessments/{aid}", headers=auth(emp_b))
    check(
        "employer B cannot read employer A's assessment",
        r.status_code in (403, 404),
        f"got {r.status_code}",
    )

    r = client.get("/api/v1/assessments", headers=auth(emp_b))
    check(
        "employer B's list excludes employer A's assessment",
        r.status_code == 200 and all(x["id"] != aid for x in r.json()),
        r.text,
    )

    # --- Cross-tenant writes ------------------------------------------------
    r = client.patch(
        f"/api/v1/assessments/{aid}", headers=auth(emp_b), json={"title": "hijacked"}
    )
    check(
        "employer B cannot modify employer A's assessment",
        r.status_code in (403, 404),
        f"got {r.status_code}",
    )

    r = client.delete(f"/api/v1/assessments/{aid}", headers=auth(emp_b))
    check(
        "employer B cannot delete employer A's assessment",
        r.status_code in (403, 404),
        f"got {r.status_code}",
    )

    # Confirm it really is intact rather than merely reported as refused.
    r = client.get(f"/api/v1/assessments/{aid}", headers=auth(emp_a))
    check(
        "assessment survived both attempts with its title",
        r.status_code == 200 and r.json()["title"] == "A's assessment",
        r.text,
    )

    # --- Role boundaries ----------------------------------------------------
    r = client.get("/api/v1/assessments", headers=auth(cand_1))
    check("candidate cannot list employer assessments", r.status_code == 403, f"got {r.status_code}")

    r = client.post(
        "/api/v1/assessments", headers=auth(cand_1), json={"title": "x", "role_title": "y"}
    )
    check("candidate cannot create an assessment", r.status_code == 403, f"got {r.status_code}")

    # --- The regression this file was written for ---------------------------
    # An attempt whose candidate_user_id was never recorded must not be
    # readable by an arbitrary candidate. Previously `None` matched everyone.
    import asyncio

    async def seed_unowned_attempt():
        repo = get_repository()
        doc = {
            "id": f"attempt-no-owner-{RUN}",
            "assessment_id": aid,
            "org_id": None,
            "candidate_user_id": None,
            "candidate_username": None,
            "status": "in_progress",
        }
        await repo.insert("attempts", doc)

    asyncio.run(seed_unowned_attempt())

    r = client.get(f"/api/v1/workspace/attempts/attempt-no-owner-{RUN}", headers=auth(cand_2))
    check(
        "unowned attempt is NOT readable by an arbitrary candidate",
        r.status_code in (403, 404),
        f"got {r.status_code} -- this is the IDOR; `None` must not match every user",
    )

    # --- Unauthenticated ----------------------------------------------------
    r = client.get("/api/v1/assessments")
    check("no token is rejected", r.status_code == 401, f"got {r.status_code}")

    r = client.get("/api/v1/assessments", headers={"Authorization": "Bearer not-a-jwt"})
    check("garbage token is rejected", r.status_code == 401, f"got {r.status_code}")

    # A token signed with the wrong key must not be accepted. This is the
    # assertion that would have made the JWT_SECRET_KEY/JWT_SECRET mismatch
    # visible, had the wrong key ever been the *only* one accepted.
    import jwt as pyjwt

    forged = pyjwt.encode(
        {"sub": "whoever", "role": "employer_admin", "org_id": "any"},
        "a-different-secret-entirely",
        algorithm="HS256",
    )
    r = client.get("/api/v1/assessments", headers=auth(forged))
    check("token signed with the wrong secret is rejected", r.status_code == 401, f"got {r.status_code}")

    print(chr(10) + "[AUTHZ] logout actually revokes")
    import time

    tok = signup(f"rev-{RUN}@cand.example.com", f"rev{RUN}")
    check("a fresh token works",
          client.get("/api/v1/auth/me", headers=auth(tok)).status_code == 200)

    # iat has one-second resolution and the check is a strict <, so a token
    # minted in the same second as the logout is deliberately spared.
    time.sleep(1.1)
    r = client.post("/api/v1/auth/logout", headers=auth(tok))
    check("logout succeeds", r.status_code == 200, r.text[:80])

    # Before this existed, logout was purely client-side and the token stayed
    # valid for the rest of its hour -- which on a shared machine is the whole
    # point of logging out, undone.
    check("the token is dead afterwards",
          client.get("/api/v1/auth/me", headers=auth(tok)).status_code == 401)
    check("logout itself requires a token",
          client.post("/api/v1/auth/logout").status_code == 401)

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
