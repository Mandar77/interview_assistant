"""
A candidate's practice history, kept on the server rather than in their browser.
Location: backend/services/practice_service/routes.py

The defect
----------
Practice history lived entirely in `localStorage`, keyed by user id
(`frontend/src/lib/sessionHistory.ts`). It worked, and it was scoped properly,
and it was still lost the moment anyone cleared their browser data, switched
to a laptop, or opened the site in a different browser. Silently: nothing told
them it had gone, and there was nothing to restore it from.

That also made an account nearly pointless for a candidate. Signing in bought
them a history that behaved exactly like not signing in.

Decisions worth stating
-----------------------
**Ids are scoped by user.** A row's id is `{user_id}:{session_id}`, so one
person cannot address, overwrite or read another's row even if the session ids
collide. The ownership check is structural rather than a filter somebody has
to remember to apply.

**Fifty rows per user is the retention policy.** The browser store kept the
last fifty; this keeps the same number and prunes the oldest on write. No
separate expiry job and no new setting: the cap is what stops an account
growing without bound, and a practice session is the candidate's own data with
no reason to expire on a clock.

**A null score stays null.** An engine that was not assessed -- no camera, no
microphone -- is not an engine that scored zero. Zero is a real, bad score and
would drag an average down for a measurement nobody took.

**Bulk import skips bad rows rather than failing.** Import exists to carry
history up out of localStorage, where records have been through several
schema versions. One unparseable date must not throw the other forty-nine
away, so the response says exactly what was skipped and why.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from db import get_repository
from models.platform_schemas import PublicUser
from services.auth_service.dependencies import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter()

COLLECTION = "practice_sessions"

#: Matches what the browser store kept, so moving to the server neither gains
#: nor loses history for anyone who already had some.
MAX_SESSIONS_PER_USER = 50

#: One import carries a full browser bucket, which held at most fifty. The
#: slack is for duplicates and legacy rows that will be skipped anyway.
MAX_IMPORT_ROWS = 200

#: Scores are a fixed set of evaluation engines -- about eight. The cap is a
#: bound on a dict an untrusted client supplies the keys of.
MAX_ENGINES = 32
MAX_ID_CHARS = 128
MAX_TYPE_CHARS = 64
MAX_QUESTIONS = 1000

SCORE_MIN = 0.0
SCORE_MAX = 100.0


class SessionPayload(BaseModel):
    session_id: str = Field(min_length=1, max_length=MAX_ID_CHARS)
    date: str = Field(min_length=1, max_length=64)
    interview_type: str = Field(default="technical", max_length=MAX_TYPE_CHARS)
    engine_scores: Dict[str, Optional[float]] = Field(default_factory=dict)
    questions_count: int = 0


class ImportRequest(BaseModel):
    sessions: List[SessionPayload] = Field(default_factory=list)


def _utc_iso(raw: str) -> Optional[str]:
    """Normalise a timestamp to UTC ISO-8601, or None if it cannot be read.

    Normalising matters for more than tidiness: rows are ordered by this field
    as a string, and '2026-12-13T10:00:00+05:00' sorts after
    '2026-12-13T10:00:00Z' lexicographically while being five hours earlier.
    Mixed offsets would quietly scramble a candidate's history.
    """
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _clean_scores(raw: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    """Clamp scores into range, keeping null as null.

    Clamping rather than rejecting: a stray out-of-range value should not make
    a whole session unstorable. Null is preserved exactly -- see the module
    docstring on why it must not become zero.
    """
    out: Dict[str, Optional[float]] = {}
    for name, value in list(raw.items())[:MAX_ENGINES]:
        key = str(name)[:MAX_TYPE_CHARS]
        if value is None:
            out[key] = None
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number or number in (float("inf"), float("-inf")):
            continue  # NaN and infinities are not scores
        out[key] = max(SCORE_MIN, min(SCORE_MAX, number))
    return out


def _row_id(user_id: str, session_id: str) -> str:
    return f"{user_id}:{session_id}"


def _to_row(user: PublicUser, payload: SessionPayload) -> Tuple[Optional[Dict[str, Any]], str]:
    """Build a storable row, or explain why the payload cannot become one."""
    session_id = payload.session_id.strip()
    if not session_id:
        return None, "session_id is empty"
    when = _utc_iso(payload.date)
    if when is None:
        return None, f"date {payload.date!r} is not a readable timestamp"
    return {
        "id": _row_id(user.id, session_id),
        "user_id": user.id,
        "session_id": session_id,
        "date": when,
        "interview_type": (payload.interview_type or "technical").strip()[:MAX_TYPE_CHARS],
        "engine_scores": _clean_scores(payload.engine_scores),
        "questions_count": max(0, min(int(payload.questions_count or 0), MAX_QUESTIONS)),
    }, ""


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    """Only the fields the browser store had. user_id stays server-side."""
    return {
        "session_id": row.get("session_id", ""),
        "date": row.get("date", ""),
        "interview_type": row.get("interview_type", "technical"),
        "engine_scores": row.get("engine_scores") or {},
        "questions_count": row.get("questions_count", 0),
    }


async def _mine(user: PublicUser) -> List[Dict[str, Any]]:
    repo = get_repository()
    return await repo.find(COLLECTION, where={"user_id": user.id},
                           order_by="date", descending=True)


async def _prune(user: PublicUser) -> int:
    """Drop everything past the cap, oldest first. Returns how many went."""
    rows = await _mine(user)
    if len(rows) <= MAX_SESSIONS_PER_USER:
        return 0
    repo = get_repository()
    doomed = rows[MAX_SESSIONS_PER_USER:]
    for row in doomed:
        await repo.delete(COLLECTION, row["id"])
    return len(doomed)


@router.get("/sessions")
async def list_my_sessions(user: PublicUser = Depends(get_current_user)):
    """This user's practice history, newest first."""
    rows = await _mine(user)
    return {
        "sessions": [_public(r) for r in rows[:MAX_SESSIONS_PER_USER]],
        "max_kept": MAX_SESSIONS_PER_USER,
    }


@router.post("/sessions")
async def save_my_session(
    payload: SessionPayload, user: PublicUser = Depends(get_current_user)
):
    """Record one finished practice interview.

    Upsert, not insert: the results page can re-run its effect, and a retried
    save must not produce a second copy of the same session.
    """
    row, why = _to_row(user, payload)
    if row is None:
        raise HTTPException(status_code=422, detail=why)

    repo = get_repository()
    await repo.upsert(COLLECTION, row)
    pruned = await _prune(user)
    return {"saved": True, "session_id": row["session_id"], "pruned": pruned}


@router.post("/sessions/import")
async def import_my_sessions(
    req: ImportRequest, user: PublicUser = Depends(get_current_user)
):
    """Carry a browser's history up to the server.

    Called once per device when the server turns out to hold fewer sessions
    than localStorage does. Idempotent: ids are derived from the session id, so
    re-importing overwrites rather than duplicating.
    """
    if len(req.sessions) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=422,
            detail=f"Import is limited to {MAX_IMPORT_ROWS} sessions at a time.",
        )

    repo = get_repository()
    imported = 0
    skipped: List[Dict[str, str]] = []
    for payload in req.sessions:
        row, why = _to_row(user, payload)
        if row is None:
            # Named, not silently dropped: an import that says "50 imported"
            # while having binned three is the kind of quiet loss this whole
            # endpoint exists to stop.
            skipped.append({"session_id": payload.session_id[:MAX_ID_CHARS], "reason": why})
            continue
        await repo.upsert(COLLECTION, row)
        imported += 1

    pruned = await _prune(user)
    return {"imported": imported, "skipped": skipped, "pruned": pruned}
