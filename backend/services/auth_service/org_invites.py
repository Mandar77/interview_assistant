"""
Inviting a colleague into your organisation.
Location: backend/services/auth_service/org_invites.py

The gap this closes
-------------------
An organisation could only ever have one user. `signup` creates a brand-new
`Organization` for every `employer_admin` -- it never looks one up -- and sets
`org_id = None` for anybody else, so an `employer_member` signed up and then
got 403 "No organization associated" on every employer endpoint. There was no
invite, join or member route anywhere.

That made two shipped features unreachable in production rather than merely
unused: the scorecard's rule that you cannot read another reviewer's review
until you file your own, and blind review's rule that the name lifts per
reviewer. Both need two people in one org. Both were covered by tests that
construct two users sharing an `org_id` directly, which is why nothing was
red while the product could not produce the situation at all.

Six properties, and the reasons
-------------------------------
**The token is never stored.** Only its SHA-256 digest is. A leaked database
should not hand somebody a working key to an organisation, and the plaintext
exists exactly once, in the response that creates it. So an invite link cannot
be shown again later -- it is reissued instead, which is the same bargain a
personal access token makes and for the same reason.

**SHA-256 rather than Argon2id, deliberately.** Passwords get the slow hash
because they are low-entropy and chosen by humans. This is 256 bits from
`secrets`, so brute force is not the threat, and a deliberately slow hash on a
public lookup endpoint is a denial-of-service lever pointed at ourselves.

**Bound to one email.** Only the address the invite names can accept it. A
link that anybody could redeem turns one forwarded email into an unbounded
membership, and membership here means reading every candidate's submission.

**Single use.** Accepting consumes it. Without that, one leaked link is a
standing invitation.

**It expires.** Seven days. An invite nobody accepted is far more likely to
have been forgotten than to still be wanted.

**It cannot escalate past the inviter.** Only an `employer_admin` may invite,
and only into their OWN org -- the org id comes from the stored invite, never
from the request. The role is limited to the two employer roles, and defaults
to `employer_member`, because the common case is a reviewer and the safe
default for a privilege is the smaller one.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

#: How long an unaccepted invite stays good.
INVITE_TTL_DAYS = 7

#: Bytes of entropy behind the token. 32 is 256 bits, which is why the digest
#: below can be a fast hash without brute force being a consideration.
TOKEN_BYTES = 32

#: Roles an invite may confer. `candidate` is absent on purpose: a candidate
#: has no org and inviting one into yours would give them the recruiter panel.
INVITABLE_ROLES = ("employer_member", "employer_admin")

DEFAULT_ROLE = "employer_member"


def mint_token() -> str:
    """A fresh invite token. The only time the plaintext exists."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def digest(token: str) -> str:
    """What gets stored. See the module comment on why this is not Argon2id."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def normalise_email(email: str) -> str:
    """Lowercased and trimmed, so acceptance is not defeated by a capital."""
    return (email or "").strip().lower()


def clean_role(role: Optional[str]) -> str:
    """An invitable role, or the smaller of the two.

    Anything unrecognised becomes `employer_member` rather than raising: the
    failure mode of a typo should be too little privilege, never too much.
    """
    value = (role or "").strip().lower()
    return value if value in INVITABLE_ROLES else DEFAULT_ROLE


def build(
    *,
    org_id: str,
    org_name: Optional[str],
    email: str,
    role: Optional[str],
    invited_by: str,
    invited_by_username: Optional[str],
    now: Optional[datetime] = None,
) -> tuple[Dict[str, Any], str]:
    """A stored invite and the plaintext token to hand over once."""
    moment = now or datetime.now(timezone.utc)
    token = mint_token()
    invite = {
        "id": secrets.token_urlsafe(12),
        "org_id": org_id,
        "org_name": org_name,
        "email": normalise_email(email),
        "role": clean_role(role),
        "token_hash": digest(token),
        "invited_by": invited_by,
        "invited_by_username": invited_by_username,
        "created_at": moment.isoformat().replace("+00:00", "Z"),
        "expires_at": (moment + timedelta(days=INVITE_TTL_DAYS))
        .isoformat()
        .replace("+00:00", "Z"),
        "accepted_at": None,
        "accepted_by": None,
        "revoked_at": None,
    }
    return invite, token


def _parse(moment: Optional[str]) -> Optional[datetime]:
    if not moment:
        return None
    try:
        return datetime.fromisoformat(str(moment).replace("Z", "+00:00"))
    except ValueError:
        return None


def state(invite: Optional[Dict[str, Any]], *, now: Optional[datetime] = None) -> str:
    """pending | accepted | revoked | expired | unknown.

    Four distinct answers rather than a boolean, because "this link was
    already used", "somebody cancelled it" and "it ran out" send a person to
    three different next steps.
    """
    if not invite:
        return "unknown"
    if invite.get("revoked_at"):
        return "revoked"
    if invite.get("accepted_at"):
        return "accepted"
    expires = _parse(invite.get("expires_at"))
    if expires and (now or datetime.now(timezone.utc)) >= expires:
        return "expired"
    return "pending"


def refusal(invite_state: str) -> str:
    """What to tell somebody whose link will not work."""
    return {
        "unknown": "That invite link is not valid.",
        "accepted": "That invite has already been used. Ask for a new one.",
        "revoked": "That invite was cancelled. Ask for a new one.",
        "expired": "That invite has expired. Ask for a new one.",
    }.get(invite_state, "That invite link is not valid.")


def preview(invite: Dict[str, Any], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """What an unauthenticated visitor holding the link may be told.

    The org name and the role, so the signup page can say what is being joined
    -- and the email, so somebody who was forwarded the link learns it is not
    for them before they fill in a password rather than after.

    Deliberately NOT here: the org id, who invited them, or anything about the
    organisation's work. The holder of the link has proved only that they hold
    the link.
    """
    return {
        "org_name": invite.get("org_name"),
        "email": invite.get("email"),
        "role": invite.get("role"),
        "expires_at": invite.get("expires_at"),
        "state": state(invite, now=now),
    }


def for_admin(invites: Sequence[Dict[str, Any]], *, now: Optional[datetime] = None):
    """The org's invites for the person who sent them, newest first.

    `token_hash` is dropped: it is not the token, but it is the only secret in
    the row and an admin has no use for it. Everything else is theirs.
    """
    rows = [
        {**{k: v for k, v in i.items() if k != "token_hash"}, "state": state(i, now=now)}
        for i in invites
    ]
    return sorted(rows, key=lambda r: str(r.get("created_at") or ""), reverse=True)


def acceptable_by(invite: Dict[str, Any], email: str) -> bool:
    """Whether this address is the one the invite names."""
    return normalise_email(email) == normalise_email(invite.get("email", ""))
