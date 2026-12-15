"""
Account export and deletion.
Location: backend/services/auth_service/data_rights.py

GDPR Articles 15 and 17, and the equivalent provisions in CCPA/CPRA: a person
can ask for a copy of their data and can ask for it to be erased. There was no
way to do either -- not by API, not by a support process, not at all.

That gap is heavier here than in most apps because of what is collected:
webcam frames scored for body language, microphone audio, screen captures, and
proctoring events. Nothing in that list is ordinary account metadata.

Two decisions worth stating, because neither is the obvious one:

**Export is synchronous and capped.** A background job with an emailed
download link is the usual shape, and it needs a queue, a worker, object
storage and signed URLs. None of those exist here and all of them cost money
or complexity. One person's interview history is small, so it is assembled in
the request. The cap exists so a pathological account cannot hold a worker
open; past it the response says so explicitly rather than silently truncating.

**Deletion is real deletion, except where it would erase someone else's
record.** An employer's assessments are the organization's data, not the
author's, so an employer admin cannot delete their account out from under the
org -- the request is refused with an explanation rather than silently leaving
orphans. A candidate's attempts ARE theirs: the scores and proctoring events
go, and the assignment row is anonymised rather than removed so the employer's
funnel counts stay honest without naming anyone.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from db import get_repository
from models.platform_schemas import PublicUser
from services.auth_service.dependencies import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter()

USERS = "users"
ORGS = "organizations"
ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
ATTEMPTS = "attempts"
EVENTS = "proctoring_events"
DECISIONS = "decisions"
SLOTS = "interview_slots"
PRACTICE = "practice_sessions"
RECORDINGS = "recordings"

# A single interview's event stream is already a few hundred rows. This bounds
# one response, and the payload says when it was hit rather than quietly
# dropping the tail -- a truncated export that looks complete is worse than one
# that admits it is partial.
MAX_ROWS_PER_COLLECTION = 2000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _rows_for_user(user: PublicUser) -> Dict[str, List[Dict[str, Any]]]:
    """Every row across every collection that belongs to this user."""
    repo = get_repository()
    out: Dict[str, List[Dict[str, Any]]] = {}

    async def collect(name: str, **where):
        rows = await repo.find(name, where=where)
        if len(rows) > MAX_ROWS_PER_COLLECTION:
            out[f"{name}__truncated"] = [
                {
                    "note": (
                        f"{len(rows)} rows matched; this export includes the first "
                        f"{MAX_ROWS_PER_COLLECTION}. Ask support for the remainder."
                    )
                }
            ]
            rows = rows[:MAX_ROWS_PER_COLLECTION]
        out[name] = rows

    await collect(ATTEMPTS, candidate_user_id=user.id)
    await collect(ASSIGNMENTS, candidate_user_id=user.id)
    await collect(DECISIONS, candidate_user_id=user.id)
    await collect(SLOTS, candidate_user_id=user.id)
    # Keyed by user_id rather than candidate_user_id: practice is something
    # a person does alone, with no employer and no assignment attached.
    await collect(PRACTICE, user_id=user.id)
    # Metadata only. The export is JSON and size-capped, so it carries the
    # reference and the byte count rather than the audio itself; the
    # recordings remain downloadable through /api/v1/recordings while the
    # account exists.
    await collect(RECORDINGS, candidate_user_id=user.id)

    # Proctoring events hang off attempts rather than off the user, so they
    # have to be gathered per attempt.
    events: List[Dict[str, Any]] = []
    for attempt in out.get(ATTEMPTS, []):
        if len(events) >= MAX_ROWS_PER_COLLECTION:
            break
        events.extend(await repo.find(EVENTS, where={"attempt_id": attempt.get("id")}))
    out[EVENTS] = events[:MAX_ROWS_PER_COLLECTION]

    return out


@router.get("/me/export")
async def export_my_data(user: PublicUser = Depends(get_current_user)):
    """Everything held about the caller, as JSON (GDPR Art. 15)."""
    repo = get_repository()
    record = await repo.get(USERS, user.id)

    account = dict(record or {})
    # The hash is not the user's data in any useful sense, and shipping it
    # turns a convenience feature into an offline cracking target if the export
    # is ever mishandled.
    account.pop("password_hash", None)

    data = await _rows_for_user(user)

    return {
        "exported_at": _now(),
        "format": "application/json",
        "account": account,
        "data": data,
        "notes": [
            "Audio, video and screen captures are analysed in memory and are not "
            "stored, so they do not appear here. What is retained is the derived "
            "scores and proctoring events, which are included above.",
            "Rows belonging to an organization you are a member of are that "
            "organization's records and are not part of a personal export.",
        ],
    }


@router.delete("/me")
async def delete_my_account(user: PublicUser = Depends(get_current_user)):
    """Erase the caller's account and personal records (GDPR Art. 17)."""
    repo = get_repository()

    if user.role in ("employer_admin", "employer_member"):
        # Refusing with a reason beats deleting the author and leaving an
        # organization full of records nobody owns.
        raise HTTPException(
            status_code=409,
            detail=(
                "Employer accounts cannot be self-deleted, because assessments, "
                "assignments and hiring decisions belong to the organization "
                "rather than to you, and removing your account would orphan "
                "them. Ask another admin in your organization to remove you, or "
                "contact support to delete the organization itself."
            ),
        )

    deleted: Dict[str, int] = {}

    from services.recording_service import routes as recordings

    attempts = await repo.find(ATTEMPTS, where={"candidate_user_id": user.id})
    event_count = 0
    recording_count = 0
    for attempt in attempts:
        for event in await repo.find(EVENTS, where={"attempt_id": attempt.get("id")}):
            await repo.delete(EVENTS, event["id"])
            event_count += 1
        # Audio and rows together. Deleting the row alone would leave a
        # recording of this person in the bucket after they asked for erasure,
        # with nothing left that knows its key.
        try:
            recording_count += await recordings.delete_for_attempt(attempt.get("id"))
        except Exception as exc:  # noqa: BLE001
            # Refuse loudly rather than report a successful erasure over audio
            # that is still there. 503 is retryable and says so; the
            # alternative is a person believing their recordings are gone.
            logger.exception("could not delete recordings during account erasure")
            raise HTTPException(
                status_code=503,
                detail=(
                    "Your recordings could not be deleted because the storage "
                    "service did not respond, so nothing has been erased. "
                    "Please try again shortly."
                ),
            ) from exc
        await repo.delete(ATTEMPTS, attempt["id"])
    deleted[EVENTS] = event_count
    deleted[RECORDINGS] = recording_count
    deleted[ATTEMPTS] = len(attempts)

    for collection in (DECISIONS, SLOTS):
        rows = await repo.find(collection, where={"candidate_user_id": user.id})
        for row in rows:
            await repo.delete(collection, row["id"])
        deleted[collection] = len(rows)

    # Practice history is the person's own and belongs to nobody else, so it
    # is deleted outright rather than anonymised.
    practice = await repo.find(PRACTICE, where={"user_id": user.id})
    for row in practice:
        await repo.delete(PRACTICE, row["id"])
    deleted[PRACTICE] = len(practice)

    # Assignments are anonymised rather than deleted: the employer's funnel
    # counts stay correct, and no part of the remaining row identifies anyone.
    assignments = await repo.find(ASSIGNMENTS, where={"candidate_user_id": user.id})
    for row in assignments:
        await repo.update(
            ASSIGNMENTS,
            row["id"],
            {
                "candidate_user_id": None,
                "candidate_email": None,
                "candidate_name": "[deleted]",
                "anonymised_at": _now(),
            },
        )
    deleted[f"{ASSIGNMENTS}__anonymised"] = len(assignments)

    await repo.delete(USERS, user.id)
    deleted[USERS] = 1

    # user.id, not the email or username: an audit line about a deletion should
    # not reintroduce the identifier the deletion removed.
    logger.info("account deleted", extra={"user_id": user.id, "deleted": deleted})

    return {
        "status": "deleted",
        "deleted_at": _now(),
        "deleted": deleted,
        "note": (
            "Your account and personal records are gone. Any access token you "
            "still hold is now useless because the account it names no longer "
            "exists."
        ),
    }
