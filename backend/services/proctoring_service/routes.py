"""
Proctoring & Attempt API Routes - Candidate "Interview Workspace" (Phase 11).
Location: backend/services/proctoring_service/routes.py

Candidate-facing: launch an assigned assessment, log proctoring violations,
submit answers (auto + AI scored). Employer-facing reads live in the recruiter
panel (Phase 13C) but attempt scoring happens here so the candidate flow owns
its lifecycle.
"""

from __future__ import annotations

import logging
from typing import List, Optional

import secrets as _secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from config.settings import settings

from db import get_repository
from models.platform_schemas import (
    AnswerSubmission,
    Assessment,
    AssessmentAttempt,
    ProctoringEvent,
    ProctoringEventType,
    PublicUser,
)
from services.auth_service.dependencies import get_current_user
from services.proctoring_service.expiry import (
    DEFAULT_BATCH,
    count_expired,
    find_expired,
)
from services.proctoring_service.scorer import score_attempt
from services.proctoring_service.timing import (
    clamp_extra_time,
    compute_deadline,
    is_past_grace,
    iso,
    seconds_remaining,
    utc_now,
)

logger = logging.getLogger(__name__)

router = APIRouter()

ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
ATTEMPTS = "attempts"
EVENTS = "proctoring_events"


# =============================================================================
# Request models
# =============================================================================

class StartAttemptRequest(BaseModel):
    assignment_id: str


class LogEventRequest(BaseModel):
    attempt_id: str
    type: ProctoringEventType
    detail: Optional[str] = None


class SubmitAttemptRequest(BaseModel):
    attempt_id: str
    answers: List[AnswerSubmission]


class AutosaveRequest(BaseModel):
    attempt_id: str
    answers: List[AnswerSubmission]


# =============================================================================
# Helpers
# =============================================================================

async def _owned_attempt(attempt_id: str, user: PublicUser) -> dict:
    repo = get_repository()
    attempt = await repo.get(ATTEMPTS, attempt_id)
    if not attempt:
        raise HTTPException(status_code=404, detail="Attempt not found")
    # Candidate owns their attempt; employer of the org may also read it.
    #
    # `None` used to be accepted here alongside user.id, which meant an attempt
    # whose candidate_user_id was never set matched EVERY candidate -- any
    # authenticated candidate could read any unowned attempt by guessing its id.
    # An unset owner is now a denial, not a wildcard.
    if user.role == "candidate":
        owner_id = attempt.get("candidate_user_id")
        owns_by_id = owner_id is not None and owner_id == user.id
        owns_by_name = attempt.get("candidate_username") == user.username
        if not (owns_by_id or owns_by_name):
            raise HTTPException(status_code=403, detail="Not your attempt")
    elif user.role in ("employer_admin", "employer_member") and attempt.get("org_id") != user.org_id:
        raise HTTPException(status_code=403, detail="Not your organization's attempt")
    return attempt


async def _in_progress_attempt(assignment_id: str, user: PublicUser) -> Optional[dict]:
    """The candidate's existing attempt at this assignment, if there is one.

    Scoped by candidate as well as assignment. An assignment is per-candidate
    already, but relying on that would mean a mis-set candidate field on one
    assignment hands someone else's attempt -- and their answers -- to whoever
    opens it next. Cheap to check, expensive to get wrong.
    """
    rows = await get_repository().find(ATTEMPTS, where={"assignment_id": assignment_id})
    mine = [
        r for r in rows
        if r.get("candidate_user_id") == user.id
        or r.get("candidate_username") == user.username
    ]
    if not mine:
        return None
    # Newest wins. Older rows exist because start_attempt used to create a new
    # attempt on every call, so real data has duplicates that predate the fix.
    mine.sort(key=lambda r: r.get("started_at") or "", reverse=True)
    return mine[0]


async def _finalise(
    attempt: dict, assessment: dict, answers_source: list, *, expired: bool
) -> dict:
    """Score an attempt and close it.

    Shared by the candidate pressing submit and by the expiry sweep. One
    implementation on purpose: two paths that both decide what a finished
    attempt looks like would drift, and the one nobody watches -- the sweep,
    which runs unattended -- is the one that would drift silently.
    """
    repo = get_repository()
    attempt_id = attempt["id"]

    answers = [dict(a) for a in answers_source]
    # carry attempt id into each answer for AI scoring traceability
    for a in answers:
        a["attempt_id"] = attempt_id

    scoring = score_attempt(assessment, answers)

    # Aggregate proctoring events into a summary.
    events = await repo.find(EVENTS, where={"attempt_id": attempt_id})
    summary: dict = {}
    for ev in events:
        summary[ev["type"]] = summary.get(ev["type"], 0) + 1

    updated = await repo.update(
        ATTEMPTS,
        attempt_id,
        {
            "status": "submitted",
            "answers": answers,
            "overall_score": scoring["overall_score"],
            "scoring": scoring,
            "proctoring_summary": summary,
            "expired": expired,
            # iso() rather than datetime.utcnow().isoformat(): the old call
            # produced a naive string with no offset, which reads as local
            # time to anything that parses it. Every other timestamp this
            # attempt carries is now explicitly UTC.
            "submitted_at": iso(utc_now()),
        },
    )
    if attempt.get("assignment_id"):
        await repo.update(ASSIGNMENTS, attempt["assignment_id"], {"status": "submitted"})

    return {
        "attempt_id": attempt_id,
        "overall_score": scoring["overall_score"],
        "submitted_at": updated.get("submitted_at"),
    }


def _candidate_safe_assessment(assessment: dict) -> dict:
    """Strip answer keys (correct MCQ options, hidden test outputs) for candidates."""
    sections = []
    for section in assessment.get("sections", []):
        questions = []
        for q in section.get("questions", []):
            safe = dict(q)
            if safe.get("options"):
                safe["options"] = [
                    {"id": o["id"], "text": o["text"]} for o in safe["options"]
                ]
            if safe.get("test_cases"):
                safe["test_cases"] = [
                    tc for tc in safe["test_cases"] if not tc.get("is_hidden")
                ]
            questions.append(safe)
        sections.append({**section, "questions": questions})
    return {
        "id": assessment["id"],
        "title": assessment.get("title"),
        "description": assessment.get("description"),
        "sections": sections,
        "permissions": assessment.get("permissions", {}),
        "setup_guides": assessment.get("setup_guides", []),
    }


# =============================================================================
# Candidate endpoints
# =============================================================================

@router.get("/my-assignments")
async def my_assignments(user: PublicUser = Depends(get_current_user)):
    """List assessments assigned to the current candidate (by username or id)."""
    repo = get_repository()
    by_username = await repo.find(ASSIGNMENTS, where={"candidate_username": user.username})
    by_id = await repo.find(ASSIGNMENTS, where={"candidate_user_id": user.id})
    seen = {}
    for a in by_username + by_id:
        seen[a["id"]] = a
    out = []
    for assignment in seen.values():
        assessment = await repo.get(ASSESSMENTS, assignment["assessment_id"])
        out.append(
            {
                "assignment": assignment,
                "assessment_title": assessment.get("title") if assessment else None,
            }
        )
    return out


@router.post("/attempts/start", response_model=dict)
async def start_attempt(
    req: StartAttemptRequest, user: PublicUser = Depends(get_current_user)
):
    """Begin -- or resume -- an attempt; returns a candidate-safe view and the clock.

    Idempotent, which it was not before. The old version inserted a brand new
    attempt on every call, so refreshing the page handed the candidate a
    second attempt with a second clock, and the recruiter a pile of abandoned
    rows. With a deadline in play that is not untidiness, it is the whole hole:
    reload to reset the timer and the window never closes.

    Resuming returns the SAME attempt, the SAME deadline and whatever the last
    autosave held, so a crash, a flat battery or a closed laptop costs the
    time that passed and nothing else.
    """
    repo = get_repository()
    assignment = await repo.get(ASSIGNMENTS, req.assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    # Verify the assignment is for this candidate.
    if assignment.get("candidate_username") != user.username and assignment.get(
        "candidate_user_id"
    ) not in (user.id, None):
        raise HTTPException(status_code=403, detail="Assignment not for this candidate")

    assessment = await repo.get(ASSESSMENTS, assignment["assessment_id"])
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    existing = await _in_progress_attempt(assignment["id"], user)
    if existing is not None:
        # Already finished while they were away? Say so rather than handing
        # back a workspace whose submit button will 409.
        if existing.get("status") == "submitted":
            raise HTTPException(
                status_code=409,
                detail="This assessment has already been submitted.",
            )
        attempt_id = existing["id"]
        deadline = existing.get("deadline")
        resumed = True
        restored = existing.get("autosaved_answers") or []
    else:
        model = Assessment.model_validate(assessment)
        started = utc_now()
        extra = clamp_extra_time(assignment.get("extra_time_pct"))
        attempt = AssessmentAttempt(
            assignment_id=assignment["id"],
            assessment_id=assessment["id"],
            org_id=assignment["org_id"],
            candidate_user_id=user.id,
            candidate_username=user.username,
            started_at=iso(started),
            extra_time_pct=extra,
            deadline=iso(compute_deadline(started, model.total_duration_min(), extra)),
        )
        await repo.insert(ATTEMPTS, attempt.model_dump())
        await repo.update(ASSIGNMENTS, assignment["id"], {"status": "started"})
        attempt_id = attempt.id
        deadline = attempt.deadline
        resumed = False
        restored = []

    # server_now travels with the deadline so the browser can render a
    # countdown without trusting the device clock, which may be wrong by
    # hours. The client measures the offset once and counts down locally;
    # the server remains the only authority on whether time has run out.
    return {
        "attempt_id": attempt_id,
        "assessment": _candidate_safe_assessment(assessment),
        "deadline": deadline,
        "server_now": iso(utc_now()),
        "seconds_remaining": seconds_remaining(deadline),
        "resumed": resumed,
        "restored_answers": restored,
    }


@router.post("/attempts/autosave", response_model=dict)
async def autosave_attempt(
    req: AutosaveRequest, user: PublicUser = Depends(get_current_user)
):
    """Store the candidate's work in progress.

    Everything typed used to live in React state and nowhere else, so a
    refresh, a crash or a closed lid lost the lot. That is the single most
    enraging bug an assessment product can have, and it is also what makes a
    deadline humane: when the window closes there is something to score, so
    running out of time costs the unanswered questions rather than all of them.

    Deliberately cheap and idempotent -- last write wins, no history. Keeping
    a revision trail would be nice for replay but it is the fastest way to
    fill a 500 MB free-tier database.
    """
    attempt = await _owned_attempt(req.attempt_id, user)

    if attempt.get("status") == "submitted":
        raise HTTPException(status_code=409, detail="Attempt already submitted")

    # Past the deadline there is nothing useful to save: the snapshot that
    # will be scored was taken when the window closed. Answering 409 rather
    # than silently accepting keeps the client honest about what happened.
    if is_past_grace(attempt.get("deadline")):
        raise HTTPException(
            status_code=409,
            detail="The time limit for this assessment has passed.",
        )

    now = utc_now()
    await get_repository().update(
        ATTEMPTS,
        req.attempt_id,
        {
            "autosaved_answers": [a.model_dump() for a in req.answers],
            "autosaved_at": iso(now),
        },
    )
    return {
        "saved_at": iso(now),
        "server_now": iso(now),
        "seconds_remaining": seconds_remaining(attempt.get("deadline"), now),
    }


@router.post("/events", response_model=ProctoringEvent)
async def log_event(req: LogEventRequest, user: PublicUser = Depends(get_current_user)):
    """Append-only proctoring event log for an attempt."""
    await _owned_attempt(req.attempt_id, user)
    event = ProctoringEvent(attempt_id=req.attempt_id, type=req.type, detail=req.detail)
    await get_repository().insert(EVENTS, event.model_dump())
    return event


@router.post("/attempts/submit", response_model=dict)
async def submit_attempt(
    req: SubmitAttemptRequest, user: PublicUser = Depends(get_current_user)
):
    """Submit answers, auto/AI-score them, and persist results.

    The deadline is enforced here, and enforced in the one way that does not
    punish the candidate for it. A submission that arrives after the window
    closed is not rejected -- rejecting it would throw away everything they
    wrote, which is a far worse outcome than the overrun it punishes. Instead
    the last autosave is scored and the attempt is marked `expired`, so the
    recruiter sees work that was cut short rather than work that was late.

    A ten-second grace covers the request that left the browser just before
    the deadline and arrived just after it. Network latency should not cost
    someone their final answer.
    """
    repo = get_repository()
    attempt = await _owned_attempt(req.attempt_id, user)
    if attempt.get("status") == "submitted":
        raise HTTPException(status_code=409, detail="Attempt already submitted")

    assessment = await repo.get(ASSESSMENTS, attempt["assessment_id"])
    if not assessment:
        raise HTTPException(status_code=404, detail="Assessment not found")

    expired = is_past_grace(attempt.get("deadline"))
    if expired:
        # Score what the browser last managed to save, not what it is sending
        # now. Accepting the late payload would make the deadline advisory:
        # keep typing, submit whenever, nothing happens.
        source = attempt.get("autosaved_answers") or []
        logger.info(
            "Attempt %s submitted after its deadline; scoring the last autosave (%d answers)",
            req.attempt_id, len(source),
        )
    else:
        source = [a.model_dump() for a in req.answers]

    result = await _finalise(attempt, assessment, source, expired=expired)

    # Candidate sees their own overall score; full per-question detail is for employer.
    return {
        "attempt_id": req.attempt_id,
        "overall_score": result["overall_score"],
        "submitted_at": result["submitted_at"],
        "expired": expired,
    }


@router.get("/attempts/{attempt_id}", response_model=dict)
async def get_attempt(attempt_id: str, user: PublicUser = Depends(get_current_user)):
    """Full attempt detail. Employers see scoring + proctoring; candidates see their own."""
    attempt = await _owned_attempt(attempt_id, user)
    events = await get_repository().find(EVENTS, where={"attempt_id": attempt_id}, order_by="at", descending=False)
    return {"attempt": attempt, "events": events}


# =============================================================================
# Maintenance
# =============================================================================

@router.post("/internal/cron/expire")
async def expire_abandoned_attempts(
    limit: int = DEFAULT_BATCH,
    x_cron_secret: str = Header(default=""),
):
    """Close attempts whose window shut and nobody came back to.

    Called by the same external cron that keeps the instance warm; see
    services/proctoring_service/expiry.py for why this is a request rather
    than a background task on a container that spends most of its life
    frozen.

    Finalises from the last autosave, exactly as a late manual submit does
    -- same code path, so the two cannot drift. An abandoned attempt is
    marked `expired`, so a recruiter sees work that was cut short rather
    than a submission that never came.
    """
    configured = settings.cron_secret
    if not configured:
        # Refuse rather than run openly. This mutates candidate records.
        raise HTTPException(
            status_code=503,
            detail="Maintenance endpoints are disabled: CRON_SECRET is not set.",
        )
    # Constant time, so the response cannot be used to recover the secret a
    # character at a time.
    if not _secrets.compare_digest(x_cron_secret or "", configured):
        raise HTTPException(status_code=401, detail="Bad cron secret")

    repo = get_repository()
    open_attempts = await repo.find(ATTEMPTS, where={"status": "started"})
    due = find_expired(open_attempts, limit=limit)

    closed, failed = [], []
    for attempt in due:
        try:
            assessment = await repo.get(ASSESSMENTS, attempt.get("assessment_id"))
            if not assessment:
                # Orphaned attempt. Skipped rather than scored against
                # nothing, and reported so it does not vanish.
                failed.append({"attempt_id": attempt["id"], "reason": "assessment missing"})
                continue
            result = await _finalise(
                attempt,
                assessment,
                attempt.get("autosaved_answers") or [],
                expired=True,
            )
            closed.append(result["attempt_id"])
        except Exception as exc:  # noqa: BLE001
            # One bad attempt must not stop the sweep: the next tick would
            # hit the same one first and the backlog would never drain.
            logger.exception("Could not expire attempt %s", attempt.get("id"))
            failed.append({"attempt_id": attempt.get("id"), "reason": type(exc).__name__})

    # How much backlog is left, so the caller knows whether one tick was
    # enough. Counted from the same list this batch came from, before any
    # of it was closed, minus what actually closed.
    total_due = count_expired(open_attempts)
    remaining = max(0, total_due - len(closed))

    logger.info("Expiry sweep closed %d attempt(s), %d failed", len(closed), len(failed))
    return {
        "closed": closed,
        "failed": failed,
        "remaining": remaining,
        "batch_limit": limit,
    }


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "proctoring"}
