"""
Assigning a candidate tells the candidate.
Location: backend/tests/test_assignment_invites.py

Run: python tests/test_assignment_invites.py

The defect
----------
POST /assessments/{id}/assign wrote an assignment row and notified nobody. The
route that does send an invite, POST /recruiter/send-invite, existed, worked,
and had no caller anywhere in the frontend -- so a candidate discovered an
assessment by logging in and happening to look. The builder meanwhile said
"Assigned to 3 candidate(s)", which an employer reasonably reads as "three
people have been invited".

Two things are being asserted here, and the second is the one that is easy to
get wrong:

1. Assigning sends the invite.
2. When it CANNOT -- a username nobody has registered has no email address --
   that is reported as `no_account` and not rounded off to success. An
   employer who is told three were invited when one was not has been given a
   worse answer than no answer, because they will not follow up.

Email itself is not configured on this tier, so send_email logs instead of
sending and reports "logged". That is a real outcome, not a test artifact:
`logged` means the operator has not set SMTP, and it is deliberately distinct
from `sent` so nobody reads the log-only tier as delivery.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.INFO)

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
from services.comms_service import mailer  # noqa: E402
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
        "email": f"{label}-{RUN}@invite.example.com",
        "username": f"{label}{RUN}",
        "password": PASSWORD,
        "role": role,
    }
    if org:
        body["organization_name"] = org
    r = client.post("/api/v1/auth/signup", json=body,
                    headers={"X-Forwarded-For": f"192.0.2.{_ips}"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"], body["username"]


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def me_org(tok):
    r = client.get("/api/v1/auth/me", headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()["org_id"]


def published_assessment(emp):
    r = client.post("/api/v1/assessments", headers=auth(emp),
                    json={"title": f"Invite test {RUN}", "role_title": "Engineer"})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    # Publishing is a PATCH of status, not a /publish route -- and assigning
    # is refused until it is published.
    r = client.patch(f"/api/v1/assessments/{aid}", headers=auth(emp),
                     json={"status": "published"})
    assert r.status_code == 200, r.text
    return aid


def assign(emp, aid, usernames):
    return client.post(f"/api/v1/assessments/{aid}/assign", headers=auth(emp),
                       json={"candidate_usernames": usernames})


# ===========================================================================

def test_assigning_a_registered_candidate_invites_them():
    emp, _ = signup("emp-a", role="employer_admin", org=f"Org Inv A {RUN}")
    _, cand = signup("cand-a")
    aid = published_assessment(emp)

    sent = []
    original = mailer.send_email
    mailer.send_email = lambda to, subject, body: (
        sent.append((to, subject, body)) or {"status": "logged", "to": to}
    )
    try:
        r = assign(emp, aid, [cand])
    finally:
        mailer.send_email = original

    check("assign succeeds", r.status_code == 200, r.text[:200])
    rows = r.json() if r.status_code == 200 else []
    check("one assignment is created", len(rows) == 1, str(len(rows)))
    check("an email was actually produced", len(sent) == 1, f"{len(sent)} emails")
    if sent:
        to, subject, body = sent[0]
        check("addressed to the candidate", to == f"cand-a-{RUN}@invite.example.com", to)
        check("the subject names the assessment", f"Invite test {RUN}" in subject, subject)
        check("the body carries a link into the workspace",
              "/workspace?assignment=" in body, body[:160])
    if rows:
        check("the assignment records that it was logged, not sent",
              rows[0].get("invite_status") == "logged", repr(rows[0].get("invite_status")))


def test_a_username_nobody_registered_is_reported_not_swallowed():
    emp, _ = signup("emp-b", role="employer_admin", org=f"Org Inv B {RUN}")
    aid = published_assessment(emp)

    sent = []
    original = mailer.send_email
    mailer.send_email = lambda to, s, b: (sent.append(to) or {"status": "logged"})
    try:
        r = assign(emp, aid, [f"ghost{RUN}"])
    finally:
        mailer.send_email = original

    rows = r.json() if r.status_code == 200 else []
    check("the assignment is still created", len(rows) == 1, str(len(rows)))
    check("nothing was emailed", sent == [], repr(sent))
    if rows:
        check("it is marked no_account, not sent",
              rows[0].get("invite_status") == "no_account",
              repr(rows[0].get("invite_status")))


def test_a_mixed_batch_distinguishes_who_was_reached():
    """The case the UI reports on. One of these two people has been told."""
    emp, _ = signup("emp-c", role="employer_admin", org=f"Org Inv C {RUN}")
    _, real = signup("cand-c")
    aid = published_assessment(emp)

    original = mailer.send_email
    mailer.send_email = lambda to, s, b: {"status": "logged"}
    try:
        r = assign(emp, aid, [real, f"ghost{RUN}"])
    finally:
        mailer.send_email = original

    rows = r.json() if r.status_code == 200 else []
    by_user = {row["candidate_username"]: row.get("invite_status") for row in rows}
    check("both assignments exist", len(rows) == 2, str(len(rows)))
    check("the registered candidate was invited", by_user.get(real) == "logged", repr(by_user))
    check("the unregistered one is flagged", by_user.get(f"ghost{RUN}") == "no_account",
          repr(by_user))


def test_a_refused_smtp_server_is_not_reported_as_delivered():
    emp, _ = signup("emp-d", role="employer_admin", org=f"Org Inv D {RUN}")
    _, cand = signup("cand-d")
    aid = published_assessment(emp)

    original = mailer.send_email
    mailer.send_email = lambda to, s, b: {"status": "error", "error": "Delivery failed."}
    try:
        r = assign(emp, aid, [cand])
    finally:
        mailer.send_email = original

    rows = r.json() if r.status_code == 200 else []
    check("a refused send is marked failed",
          rows and rows[0].get("invite_status") == "failed",
          repr(rows[0].get("invite_status") if rows else None))


def test_the_manual_resend_uses_the_same_path():
    """/recruiter/send-invite is the re-send for a candidate who says the
    email never arrived. If it drifts from what assign does, the two produce
    different emails for the same thing."""
    emp, _ = signup("emp-e", role="employer_admin", org=f"Org Inv E {RUN}")
    aid = published_assessment(emp)

    sent = []
    original = mailer.send_email
    mailer.send_email = lambda to, s, b: (sent.append((to, s, b)) or {"status": "logged"})
    try:
        r = client.post("/api/v1/recruiter/send-invite", headers=auth(emp),
                        json={"candidate_email": "someone@example.com",
                              "candidate_name": "Someone",
                              "assessment_id": aid,
                              "assignment_id": "ag-123"})
    finally:
        mailer.send_email = original

    check("the resend succeeds", r.status_code == 200, r.text[:200])
    check("it produced an email", len(sent) == 1, str(len(sent)))
    if sent:
        check("with the same workspace link shape assign uses",
              "/workspace?assignment=ag-123" in sent[0][2], sent[0][2][:160])
    body = r.json() if r.status_code == 200 else {}
    check("and reports the delivery outcome",
          (body.get("email") or {}).get("status") == "logged", repr(body))


def test_deleting_an_assessment_nobody_has_been_given_is_allowed():
    emp, _ = signup("emp-h", role="employer_admin", org=f"Org Inv H {RUN}")
    aid = published_assessment(emp)

    r = client.delete(f"/api/v1/assessments/{aid}", headers=auth(emp))
    check("an unused assessment deletes", r.status_code == 200, r.text[:160])


def test_deleting_an_assigned_assessment_is_refused():
    """It used to delete the row and nothing else.

    The assignment and any attempts kept pointing at an id that no longer
    resolved: the candidate's workspace showed a card titled "Assessment",
    and the recruiter panel loaded an attempt whose questions and scorecard
    criteria had both vanished. Nothing in the UI called this route, so the
    orphaning was only reachable by API -- which is not the same as safe.
    """
    emp, _ = signup("emp-i", role="employer_admin", org=f"Org Inv I {RUN}")
    _, cand = signup("cand-i")
    aid = published_assessment(emp)

    original = mailer.send_email
    mailer.send_email = lambda to, s, b: {"status": "logged"}
    try:
        assign(emp, aid, [cand])
    finally:
        mailer.send_email = original

    r = client.delete(f"/api/v1/assessments/{aid}", headers=auth(emp))
    check("deleting an assigned assessment is refused", r.status_code == 409,
          f"got {r.status_code}")
    check("the refusal says how many are affected", "1 candidate" in r.text, r.text[:200])
    check("and points at archiving instead", "rchive" in r.text, r.text[:200])

    # The assessment survived, so the candidate's card still resolves.
    r = client.get(f"/api/v1/assessments/{aid}", headers=auth(emp))
    check("the assessment is still there", r.status_code == 200, f"got {r.status_code}")

    r = client.get("/api/v1/workspace/my-assignments",
                   headers=auth(signup("cand-i2")[0]))
    check("and listing assignments still works", r.status_code == 200, r.text[:120])


def test_an_assessment_with_attempts_is_protected_even_with_no_assignment():
    """Both halves of the guard, not just the one the happy path reaches.

    Every attempt today is created from an assignment, so checking
    assignments alone happens to cover it -- which is why removing the
    attempts check left the previous tests green. The record worth protecting
    is the attempt: it is the candidate's work. If anything ever deletes an
    assignment while its attempt remains, the assessment behind that attempt
    still must not vanish.
    """
    import asyncio

    from db import get_repository

    emp, _ = signup("emp-j", role="employer_admin", org=f"Org Inv J {RUN}")
    aid = published_assessment(emp)
    org_id = me_org(emp)

    asyncio.run(get_repository().insert("attempts", {
        "id": f"att-orphan-{RUN}",
        "assessment_id": aid,
        "assignment_id": f"gone-{RUN}",
        "candidate_user_id": f"someone-{RUN}",
        "org_id": org_id,
        "status": "submitted",
    }))

    r = client.delete(f"/api/v1/assessments/{aid}", headers=auth(emp))
    check("an assessment with an attempt and no assignment is still protected",
          r.status_code == 409, f"got {r.status_code}: {r.text[:140]}")
    check("the refusal counts the attempt", "1 attempt" in r.text, r.text[:200])


def test_an_invite_can_be_sent_again_once_the_candidate_signs_up():
    """The case the invite work created.

    Assigning a username nobody has registered records `no_account` -- which
    is honest, and useless on its own. Once that person signs up there has to
    be a way to actually tell them, and it has to update the record so the
    panel stops showing them as never reached.
    """
    emp, _ = signup("emp-k", role="employer_admin", org=f"Org Inv K {RUN}")
    aid = published_assessment(emp)
    ghost = f"latecomer{RUN}"

    original = mailer.send_email
    mailer.send_email = lambda to, s, b: {"status": "logged"}
    try:
        rows = assign(emp, aid, [ghost]).json()
    finally:
        mailer.send_email = original

    check("assigning an unregistered username records no_account",
          rows and rows[0].get("invite_status") == "no_account", repr(rows))
    assignment_id = rows[0]["id"]

    # Resending before they exist changes nothing, and says so.
    r = client.post(
        f"/api/v1/assessments/{aid}/assignments/{assignment_id}/resend",
        headers=auth(emp))
    check("resending to a non-existent account is still no_account",
          r.status_code == 200 and r.json().get("invite_status") == "no_account",
          r.text[:140])

    # Now they sign up with that username.
    client.post("/api/v1/auth/signup",
                json={"email": f"{ghost}@invite.example.com", "username": ghost,
                      "password": PASSWORD, "role": "candidate"},
                headers={"X-Forwarded-For": "198.51.100.200"})

    sent = []
    mailer.send_email = lambda to, s, b: (sent.append(to) or {"status": "logged"})
    try:
        r = client.post(
            f"/api/v1/assessments/{aid}/assignments/{assignment_id}/resend",
            headers=auth(emp))
    finally:
        mailer.send_email = original

    check("resending now reaches them", r.status_code == 200, r.text[:140])
    check("an email was produced", len(sent) == 1, f"{len(sent)} emails")
    check("and it went to their address",
          sent and sent[0] == f"{ghost}@invite.example.com", repr(sent))
    check("the outcome is no longer no_account",
          r.json().get("invite_status") == "logged", r.text[:140])

    # Persisted, not just returned: the panel reads the stored row.
    listed = client.get(f"/api/v1/assessments/{aid}/assignments", headers=auth(emp))
    row = next((x for x in listed.json() if x["id"] == assignment_id), None)
    check("the stored assignment records it too",
          row and row.get("invite_status") == "logged", repr(row))


def test_another_org_cannot_resend_an_invite():
    emp_a, _ = signup("emp-l", role="employer_admin", org=f"Org Inv L {RUN}")
    emp_b, _ = signup("emp-m", role="employer_admin", org=f"Org Inv M {RUN}")
    aid = published_assessment(emp_a)

    original = mailer.send_email
    mailer.send_email = lambda to, s, b: {"status": "logged"}
    try:
        rows = assign(emp_a, aid, [f"someone{RUN}"]).json()
    finally:
        mailer.send_email = original

    r = client.post(
        f"/api/v1/assessments/{aid}/assignments/{rows[0]['id']}/resend",
        headers=auth(emp_b))
    check("a foreign org cannot resend", r.status_code in (403, 404),
          f"got {r.status_code}")


def test_an_assignment_belonging_to_another_org_is_refused():
    """Both halves of the check, not just the one the happy path reaches.

    _owned_assessment already refuses a foreign org's assessment, so removing
    the org check on the ASSIGNMENT left every other test green. The row is
    the thing being acted on, and an assignment whose org does not match the
    assessment it hangs off is inconsistent data -- which is exactly when a
    guard has to hold rather than assume.
    """
    import asyncio

    from db import get_repository

    emp, _ = signup("emp-n", role="employer_admin", org=f"Org Inv N {RUN}")
    aid = published_assessment(emp)

    rogue_id = f"ag-rogue-{RUN}"
    asyncio.run(get_repository().insert("assignments", {
        "id": rogue_id,
        "assessment_id": aid,
        # Under an assessment this employer owns, but belonging to nobody
        # they are.
        "org_id": f"some-other-org-{RUN}",
        "candidate_username": f"notyours{RUN}",
        "status": "invited",
    }))

    r = client.post(f"/api/v1/assessments/{aid}/assignments/{rogue_id}/resend",
                    headers=auth(emp))
    check("an assignment from another org is refused even under an owned assessment",
          r.status_code == 404, f"got {r.status_code}: {r.text[:120]}")


def test_an_employer_cannot_invite_into_another_org():
    emp_a, _ = signup("emp-f", role="employer_admin", org=f"Org Inv F {RUN}")
    emp_b, _ = signup("emp-g", role="employer_admin", org=f"Org Inv G {RUN}")
    aid = published_assessment(emp_a)

    r = client.post("/api/v1/recruiter/send-invite", headers=auth(emp_b),
                    json={"candidate_email": "x@example.com", "candidate_name": "X",
                          "assessment_id": aid})
    check("a foreign org cannot send an invite for this assessment",
          r.status_code == 404, f"got {r.status_code}")
    r = assign(emp_b, aid, ["anyone"])
    check("nor assign to it", r.status_code in (403, 404), f"got {r.status_code}")


if __name__ == "__main__":
    print("=" * 62)
    print("ASSIGNMENT INVITES -- assigning someone tells them")
    print("=" * 62)

    test_assigning_a_registered_candidate_invites_them()
    test_a_username_nobody_registered_is_reported_not_swallowed()
    test_a_mixed_batch_distinguishes_who_was_reached()
    test_a_refused_smtp_server_is_not_reported_as_delivered()
    test_the_manual_resend_uses_the_same_path()
    test_deleting_an_assessment_nobody_has_been_given_is_allowed()
    test_deleting_an_assigned_assessment_is_refused()
    test_an_assessment_with_attempts_is_protected_even_with_no_assignment()
    test_an_invite_can_be_sent_again_once_the_candidate_signs_up()
    test_another_org_cannot_resend_an_invite()
    test_an_assignment_belonging_to_another_org_is_refused()
    test_an_employer_cannot_invite_into_another_org()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
