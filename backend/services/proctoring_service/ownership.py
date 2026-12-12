"""
Who is allowed to read one attempt.
Location: backend/services/proctoring_service/ownership.py

This lived inside proctoring_service/routes.py until a second service needed
it. It is in a module of its own now rather than imported across route
modules, because the alternative to sharing it is writing it twice, and the
one time it was written it was written wrong:

    owner_id in (user.id, None)

`None` was meant to tolerate older attempts whose candidate_user_id had never
been set. What it actually did was match every candidate against every
unowned attempt, so any authenticated candidate could read any such attempt
by guessing its id. test_authorization.py exists because of that line.

An auth check with a known history of being subtly wrong is the last thing
that should be copy-pasted into a new endpoint.
"""

from __future__ import annotations

from fastapi import HTTPException

from db import get_repository
from models.platform_schemas import PublicUser

ATTEMPTS = "attempts"

EMPLOYER_ROLES = ("employer_admin", "employer_member")


async def owned_attempt(attempt_id: str, user: PublicUser) -> dict:
    """The attempt, if this user may read it. Otherwise 404/403.

    A candidate owns their own attempt; an employer may read any attempt
    belonging to their organisation. An attempt with no recorded owner
    belongs to nobody -- an unset owner is a denial, never a wildcard.
    """
    repo = get_repository()
    attempt = await repo.get(ATTEMPTS, attempt_id)
    if not attempt:
        raise HTTPException(status_code=404, detail="Attempt not found")

    if user.role == "candidate":
        owner_id = attempt.get("candidate_user_id")
        owns_by_id = owner_id is not None and owner_id == user.id
        owns_by_name = attempt.get("candidate_username") == user.username
        if not (owns_by_id or owns_by_name):
            raise HTTPException(status_code=403, detail="Not your attempt")
    elif user.role in EMPLOYER_ROLES and attempt.get("org_id") != user.org_id:
        raise HTTPException(
            status_code=403, detail="Not your organization's attempt"
        )
    return attempt
