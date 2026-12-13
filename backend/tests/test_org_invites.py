"""
Inviting a colleague into your organisation.
Location: backend/tests/test_org_invites.py

Run: python tests/test_org_invites.py

The gap this closes
-------------------
An organisation could only ever have one user: signup creates a brand-new
`Organization` for every `employer_admin` and sets `org_id = None` for
everybody else, and there was no invite route. That made two shipped features
unreachable in production rather than merely unused -- the scorecard's "you
cannot read another reviewer's review until you file your own", and blind
review's "the name lifts per reviewer". Both need two people in one org.

Both were already covered by tests that construct two users sharing an
`org_id` directly, which is exactly why nothing was red while the product
could not reach the state at all. So the last section below drives the real
signup route to produce a second reviewer, and then checks that those two
features actually behave -- the join the old tests skipped.

What is asserted about the invite itself
----------------------------------------
**The token is never stored.** Only its digest. A leaked database must not
hand somebody a working key to an organisation.

**It is bound to one email.** A forwarded link is not an invitation.

**It is single use, expires, and can be revoked** -- and the four refusals
are distinguishable, because "already used", "cancelled" and "ran out" send a
person to different next steps.

**It cannot escalate.** Only an admin may invite; a member may not. The org
and the role come from the stored invite, never from the signup request, so
an invite to review cannot be redeemed for an admin account.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from db import get_repository  # noqa: E402
from models.platform_schemas import (  # noqa: E402
    JoinRequest,
    OrgInviteRequest,
    RecruiterVerdict,
    ReviewRequest,
    SignupRequest,
    UserRole,
)
from services.auth_service import org_invites as inv  # noqa: E402
from services.auth_service import routes as auth  # noqa: E402
from services.comms_service import routes as comms  # noqa: E402

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()
PW = "a-long-enough-passphrase-for-policy"


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


# =============================================================================
# The pure module
# =============================================================================

def test_the_token_is_never_the_stored_value():
    invite, token = inv.build(
        org_id="o1", org_name="Acme", email="a@example.com", role=None,
        invited_by="u1", invited_by_username="ann",
    )
    check("the stored row holds a digest", invite["token_hash"] == inv.digest(token))
    check("and not the token", token not in str(invite), "the plaintext is in the row")
    check("the digest does not reveal the token", inv.digest(token) != token)
    check("two invites get different tokens",
          inv.build(org_id="o1", org_name="A", email="b@example.com", role=None,
                    invited_by="u1", invited_by_username="ann")[1] != token)


def test_the_role_cannot_be_anything_it_likes():
    check("a member invite stays a member", inv.clean_role("employer_member") == "employer_member")
    check("an admin invite is allowed", inv.clean_role("employer_admin") == "employer_admin")
    # The failure mode of a typo should be too little privilege, never too much.
    check("a typo falls back to member", inv.clean_role("employer_adminn") == "employer_member")
    check("a candidate cannot be invited into an org",
          inv.clean_role("candidate") == "employer_member")
    check("nothing at all means member", inv.clean_role(None) == "employer_member")


def test_the_four_states_are_distinguishable():
    base = dict(org_id="o1", org_name="Acme", email="a@example.com", role=None,
                invited_by="u1", invited_by_username="ann")
    pending, _ = inv.build(**base)
    check("a fresh invite is pending", inv.state(pending) == "pending")
    check("an accepted one says so",
          inv.state({**pending, "accepted_at": "2026-01-01T00:00:00Z"}) == "accepted")
    check("a revoked one says so",
          inv.state({**pending, "revoked_at": "2026-01-01T00:00:00Z"}) == "revoked")

    old, _ = inv.build(**base, now=datetime.now(timezone.utc) - timedelta(days=inv.INVITE_TTL_DAYS + 1))
    check("an old one has expired", inv.state(old) == "expired")
    check("a missing one is unknown", inv.state(None) == "unknown")

    # Three different next steps for the person reading them.
    messages = {inv.refusal(s) for s in ("unknown", "accepted", "revoked", "expired")}
    check("each refusal reads differently", len(messages) == 4, str(messages))


def test_expiry_is_seven_days_not_whatever_the_constant_says():
    # The literal, not INVITE_TTL_DAYS: asserting against the constant would
    # pass if somebody set it to a thousand.
    invite, _ = inv.build(org_id="o1", org_name="A", email="a@example.com", role=None,
                          invited_by="u1", invited_by_username="ann",
                          now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    check("an invite is good for seven days",
          invite["expires_at"].startswith("2026-01-08"), invite["expires_at"])


def test_the_email_binding_ignores_case_and_space():
    invite, _ = inv.build(org_id="o1", org_name="A", email="  Ann@Example.COM ", role=None,
                          invited_by="u1", invited_by_username="ann")
    check("the address is stored normalised", invite["email"] == "ann@example.com",
          invite["email"])
    check("accepting with a different capitalisation works",
          inv.acceptable_by(invite, "ANN@example.com"))
    check("a different address does not", inv.acceptable_by(invite, "bob@example.com") is False)


def test_the_preview_says_little():
    invite, _ = inv.build(org_id="secret-org-id", org_name="Acme", email="a@example.com",
                          role="employer_admin", invited_by="u1", invited_by_username="ann")
    view = inv.preview(invite)
    check("it names the org so the page can say what is being joined",
          view["org_name"] == "Acme")
    # So somebody forwarded the link learns it is not for them BEFORE filling
    # in a password rather than after.
    check("and the address it was sent to", view["email"] == "a@example.com")
    check("the org id is not in it", "secret-org-id" not in str(view), str(view))
    check("nor who sent it", "invited_by" not in view and "ann" not in str(view), str(view))
    check("nor the token digest", "token_hash" not in view)


def test_the_admin_listing_drops_the_only_secret_in_the_row():
    invite, _ = inv.build(org_id="o1", org_name="A", email="a@example.com", role=None,
                          invited_by="u1", invited_by_username="ann")
    rows = inv.for_admin([invite])
    check("the digest is not handed back", "token_hash" not in rows[0], str(rows[0].keys()))
    check("but everything else is", rows[0]["email"] == "a@example.com")
    check("with a state attached", rows[0]["state"] == "pending")


# =============================================================================
# Through the real routes
# =============================================================================

def _signup(**kw):
    return asyncio.run(auth.signup(SignupRequest(**kw)))


def _join(**kw):
    """Accepting an invite. A different endpoint from signup, deliberately.

    `/signup` creates an account AND an organisation; this joins one. They
    also carry very different rate limits, because open signup is driveable
    by anybody and this needs a token an admin created.
    """
    return asyncio.run(auth.join(JoinRequest(**kw)))


def _admin(tag):
    return _signup(email=f"{tag}-admin@example.com", username=f"admin-{tag}",
                   password=PW, role=UserRole.EMPLOYER_ADMIN,
                   organization_name=f"Org {tag}")


def _invite(admin_user, email, role="employer_member"):
    return asyncio.run(auth.create_invite(
        OrgInviteRequest(email=email, role=role), admin_user
    ))


def test_an_invited_colleague_lands_in_the_same_org():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")

    joined = _join(email=f"{tag}-two@example.com", username=f"two-{tag}",
                   password=PW, invite_token=made["token"])

    # The whole point: one org, two people.
    check("the new account is in the inviter's org",
          joined.user.org_id == admin.user.org_id,
          f"{joined.user.org_id} vs {admin.user.org_id}")
    check("and is a member, not an admin",
          joined.user.role == UserRole.EMPLOYER_MEMBER, str(joined.user.role))
    check("no second organisation was created", joined.user.org_id is not None)


def test_the_invite_decides_the_role_not_the_request():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com", role="employer_member")

    # There is no role field to ask with. JoinRequest does not have one,
    # because the invite decides -- offering it would invite a choice the
    # server discards, and an invite to review must never be redeemable for
    # an admin account.
    check("JoinRequest cannot carry a role", "role" not in JoinRequest.model_fields,
          str(list(JoinRequest.model_fields)))
    check("nor an organisation name",
          "organization_name" not in JoinRequest.model_fields,
          str(list(JoinRequest.model_fields)))

    joined = _join(email=f"{tag}-two@example.com", username=f"two-{tag}",
                   password=PW, invite_token=made["token"])
    check("the account gets the invite's role",
          joined.user.role == UserRole.EMPLOYER_MEMBER, str(joined.user.role))
    check("and the inviter's org", joined.user.org_id == admin.user.org_id)


def test_an_admin_can_be_invited_when_that_is_what_was_meant():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com", role="employer_admin")
    joined = _join(email=f"{tag}-two@example.com", username=f"two-{tag}",
                   password=PW, invite_token=made["token"])
    check("an admin invite confers admin",
          joined.user.role == UserRole.EMPLOYER_ADMIN, str(joined.user.role))


def test_an_invite_is_single_use():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    _join(email=f"{tag}-two@example.com", username=f"two-{tag}", password=PW,
          invite_token=made["token"])
    try:
        _join(email=f"{tag}-three@example.com", username=f"three-{tag}",
              password=PW, invite_token=made["token"])
        check("a used invite cannot be used again", False, "no error raised")
    except HTTPException as exc:
        check("a used invite cannot be used again",
              exc.status_code == 400 and "already been used" in exc.detail, exc.detail)


def test_an_invite_is_bound_to_one_address():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    try:
        _join(email=f"{tag}-someone-else@example.com", username=f"else-{tag}",
              password=PW, invite_token=made["token"])
        check("a forwarded link is not an invitation", False, "no error raised")
    except HTTPException as exc:
        check("a forwarded link is not an invitation",
              exc.status_code == 400 and "different email" in exc.detail, exc.detail)


def test_a_revoked_invite_is_refused():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    asyncio.run(auth.revoke_invite(made["invite"]["id"], admin.user))
    try:
        _join(email=f"{tag}-two@example.com", username=f"two-{tag}", password=PW,
              invite_token=made["token"])
        check("a revoked invite is refused", False, "no error raised")
    except HTTPException as exc:
        check("a revoked invite is refused",
              exc.status_code == 400 and "cancelled" in exc.detail, exc.detail)


def test_a_nonsense_token_is_refused():
    tag = uuid.uuid4().hex[:8]
    _admin(tag)
    try:
        _join(email=f"{tag}-two@example.com", username=f"two-{tag}", password=PW,
              invite_token="not-a-real-token")
        check("a made-up token is refused", False, "no error raised")
    except HTTPException as exc:
        check("a made-up token is refused", exc.status_code == 400, exc.detail)


def test_only_an_admin_may_invite():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    member = _join(email=f"{tag}-two@example.com", username=f"two-{tag}",
                   password=PW, invite_token=made["token"])
    try:
        _invite(member.user, f"{tag}-three@example.com")
        check("a member cannot invite anybody else", False, "no error raised")
    except HTTPException as exc:
        # Otherwise anybody you invite to review can invite anybody else.
        check("a member cannot invite anybody else", exc.status_code == 403, exc.detail)


def test_an_invite_cannot_absorb_an_existing_account():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    _signup(email=f"{tag}-cand@example.com", username=f"cand-{tag}", password=PW)
    try:
        _invite(admin.user, f"{tag}-cand@example.com")
        check("an address that already has an account is refused", False, "no error raised")
    except HTTPException as exc:
        check("an address that already has an account is refused",
              exc.status_code == 409, exc.detail)


def test_the_preview_is_readable_without_an_account():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    view = asyncio.run(auth.preview_invite(made["token"]))
    check("it names the org", view["org_name"] == f"Org {tag}", str(view))
    check("and the role", view["role"] == "employer_member", str(view))
    check("and says it is usable", view["state"] == "pending", str(view))

    unknown = asyncio.run(auth.preview_invite("nonsense"))
    # A prober must not be able to tell a wrong token from a stale one.
    check("an unknown token reports a state rather than 404",
          unknown["state"] == "unknown", str(unknown))
    check("and carries no organisation", "org_name" not in unknown, str(unknown))


def test_one_org_cannot_see_anothers_invites():
    tag_a, tag_b = uuid.uuid4().hex[:8], uuid.uuid4().hex[:8]
    a = _admin(tag_a)
    b = _admin(tag_b)
    made = _invite(a.user, f"{tag_a}-two@example.com")

    theirs = asyncio.run(auth.list_invites(b.user))
    check("another org's invites are not listed",
          all(i["id"] != made["invite"]["id"] for i in theirs["invites"]),
          str(theirs))
    try:
        asyncio.run(auth.revoke_invite(made["invite"]["id"], b.user))
        check("and cannot be revoked", False, "no error raised")
    except HTTPException as exc:
        check("and cannot be revoked", exc.status_code == 404, exc.detail)


def test_the_member_list_shows_the_org():
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    _join(email=f"{tag}-two@example.com", username=f"two-{tag}", password=PW,
          invite_token=made["token"])

    listing = asyncio.run(auth.list_members(admin.user))
    names = [m["username"] for m in listing["members"]]
    check("both people are listed", len(listing["members"]) == 2, str(names))
    check("the admin sorts first", listing["members"][0]["role"] == "employer_admin",
          str(listing["members"][0]))
    check("and the caller is marked",
          sum(1 for m in listing["members"] if m["is_you"]) == 1, str(listing["members"]))
    check("no password hash is in the listing", "password_hash" not in str(listing))


# =============================================================================
# The join the old tests skipped: two real reviewers
# =============================================================================

def _two_reviewers():
    """An admin and an invited colleague, in one org, with a submitted attempt."""
    tag = uuid.uuid4().hex[:8]
    admin = _admin(tag)
    made = _invite(admin.user, f"{tag}-two@example.com")
    member = _join(email=f"{tag}-two@example.com", username=f"two-{tag}",
                   password=PW, invite_token=made["token"])

    repo = get_repository()
    assessment_id, attempt_id = f"ass-{tag}", f"att-{tag}"
    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": admin.user.org_id, "title": "Screen",
        "sections": [], "permissions": {}, "blind_review": True,
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": admin.user.org_id, "assessment_id": assessment_id,
        "assignment_id": f"asg-{tag}", "candidate_username": f"dana-{tag}",
        "status": "submitted", "overall_score": 72, "answers": [],
        "proctoring_summary": {}, "submitted_at": "2026-02-01T00:00:00Z",
    }))
    return admin.user, member.user, attempt_id, f"dana-{tag}"


def test_two_real_reviewers_do_not_overwrite_each_other():
    ann, bob, attempt_id, _ = _two_reviewers()
    asyncio.run(comms.record_review(
        ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.ADVANCE), ann))
    result = asyncio.run(comms.record_review(
        ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.REJECT), bob))
    check("both reviews exist", result["summary"]["count"] == 2, str(result["summary"]))
    check("and the disagreement is reported",
          result["summary"]["agreement"] == "split", result["summary"]["agreement"])


def test_independence_holds_between_two_real_people():
    ann, bob, attempt_id, _ = _two_reviewers()
    asyncio.run(comms.record_review(
        ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.ADVANCE,
                      note="ann's reading"), ann))

    before = asyncio.run(comms.candidate_detail(attempt_id, user=bob))["review"]
    check("bob cannot read ann's review before filing his own",
          before["others"] == [], str(before["others"]))
    check("but is told one exists", before["others_count"] == 1, str(before))
    check("and gets no summary either", before["summary"] is None, str(before))

    asyncio.run(comms.record_review(
        ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.REJECT), bob))
    after = asyncio.run(comms.candidate_detail(attempt_id, user=bob))["review"]
    check("filing unlocks hers", len(after["others"]) == 1, str(after["others"]))
    check("including her note", after["others"][0]["note"] == "ann's reading")


def test_the_blind_lifts_per_person_not_per_attempt():
    ann, bob, attempt_id, real_name = _two_reviewers()
    asyncio.run(comms.record_review(
        ReviewRequest(attempt_id=attempt_id, verdict=RecruiterVerdict.ADVANCE), ann))

    ann_rows = asyncio.run(comms.list_candidates(user=ann))
    bob_rows = asyncio.run(comms.list_candidates(user=bob))
    ann_row = next(r for r in ann_rows if r["attempt_id"] == attempt_id)
    bob_row = next(r for r in bob_rows if r["attempt_id"] == attempt_id)

    check("ann, who filed, sees the name",
          ann_row["candidate_username"] == real_name and ann_row["blinded"] is False,
          ann_row["candidate_username"])
    # If ann filing revealed the name to bob, the first reviewer to look would
    # unblind the attempt for the whole panel.
    check("bob, who has not, still does not", bob_row["blinded"] is True,
          str(bob_row["blinded"]))
    check("and the real name is absent from bob's payload",
          real_name not in str(bob_row), str(bob_row)[:160])


if __name__ == "__main__":
    print("=" * 62)
    print("ORG INVITES -- a second person in the organisation")
    print("=" * 62)

    test_the_token_is_never_the_stored_value()
    test_the_role_cannot_be_anything_it_likes()
    test_the_four_states_are_distinguishable()
    test_expiry_is_seven_days_not_whatever_the_constant_says()
    test_the_email_binding_ignores_case_and_space()
    test_the_preview_says_little()
    test_the_admin_listing_drops_the_only_secret_in_the_row()

    test_an_invited_colleague_lands_in_the_same_org()
    test_the_invite_decides_the_role_not_the_request()
    test_an_admin_can_be_invited_when_that_is_what_was_meant()
    test_an_invite_is_single_use()
    test_an_invite_is_bound_to_one_address()
    test_a_revoked_invite_is_refused()
    test_a_nonsense_token_is_refused()
    test_only_an_admin_may_invite()
    test_an_invite_cannot_absorb_an_existing_account()
    test_the_preview_is_readable_without_an_account()
    test_one_org_cannot_see_anothers_invites()
    test_the_member_list_shows_the_org()

    test_two_real_reviewers_do_not_overwrite_each_other()
    test_independence_holds_between_two_real_people()
    test_the_blind_lifts_per_person_not_per_attempt()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
