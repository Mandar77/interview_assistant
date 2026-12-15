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
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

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
from services.evaluation_service.rubric_scorer import evaluate_response
from db import retention
from services.proctoring_service import attempt_defence as defence
from services.proctoring_service.ownership import owned_attempt as _owned_attempt
from services.recording_service import routes as recordings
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
from services.question_service.defence import generate_defence_questions
from utils.concurrency import LLM_GATE

logger = logging.getLogger(__name__)

router = APIRouter()

ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
ATTEMPTS = "attempts"
EVENTS = "proctoring_events"
# Read only by the retention sweep below, which has to delete what hangs off
# an attempt along with it. Declared here rather than imported from the
# services that own them, so this module does not depend on comms or assist.
DECISIONS = "decisions"
REVIEWS = "reviews"
INTERACTIONS = "ai_interactions"
RECORDINGS = "recordings"
AUDIT_LOG = "audit_log"
ORG_INVITES = "org_invites"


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


class DefenceAnswer(BaseModel):
    """One answer to one defence question, however it was captured.

    `channel` records whether it was spoken and transcribed or typed. The
    grader does not care -- an explanation is an explanation -- but a
    reviewer reading a terse answer should be able to tell whether the
    candidate was talking to a transcriber or typing, and a cohort where
    everyone fell back to typing says the microphone path is broken.
    """

    item: int = Field(..., ge=0, le=16)
    index: int = Field(..., ge=0, le=16)
    answer: str = Field("", max_length=defence.MAX_ANSWER_CHARS)
    channel: Optional[str] = Field(None, pattern="^(spoken|typed)$")


class DefenceRequest(BaseModel):
    attempt_id: str


class DefenceSubmitRequest(BaseModel):
    attempt_id: str
    # Bounded well above MAX_TOTAL_QUESTIONS: extras are ignored by the
    # grader, which walks the plan, but an unbounded list is still a free
    # megabyte of request body.
    answers: List[DefenceAnswer] = Field(default_factory=list, max_length=32)


# =============================================================================
# Helpers
# =============================================================================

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
        # Whether there is a defence stage still to come. The client cannot
        # work this out for itself -- it does not know what counts as a
        # defensible answer -- and showing the score and then revealing a
        # further stage would read as a bait and switch.
        "defence_required": defence.defence_required(
            (assessment or {}).get("permissions")
        ),
    }


@router.get("/attempts/{attempt_id}", response_model=dict)
async def get_attempt(attempt_id: str, user: PublicUser = Depends(get_current_user)):
    """Full attempt detail. Employers see scoring + proctoring; candidates see their own."""
    attempt = await _owned_attempt(attempt_id, user)
    events = await get_repository().find(EVENTS, where={"attempt_id": attempt_id}, order_by="at", descending=False)
    if user.role == "candidate":
        # The stored defence carries `looking_for` for every question, which
        # is the answer key. The endpoint that serves the questions strips
        # it; this closes the other door into the same field.
        attempt = defence.redact_for_candidate(attempt)
    return {"attempt": attempt, "events": events}


# =============================================================================
# Defence: accounting for the code you submitted
# =============================================================================
#
# Three endpoints, and the split matters. Generation and grading are separate
# calls because they happen minutes apart with a human talking in between,
# and skipping is its own call rather than "submit with nothing in it",
# because a client that drops its payload would otherwise silently record a
# deliberate refusal. See services/proctoring_service/attempt_defence.py.


async def _defence_attempt(attempt_id: str, user: PublicUser) -> tuple:
    """The attempt and its assessment, if a defence may be run on it.

    Only the candidate who sat it. An employer may READ any attempt in their
    org, which is what owned_attempt allows, and that is right for the panel
    -- but it would also let them generate and answer the defence on
    somebody else's behalf, which is not a thing that should be possible at
    all, let alone by accident.
    """
    attempt = await _owned_attempt(attempt_id, user)
    if user.role != "candidate":
        raise HTTPException(
            status_code=403, detail="Only the candidate can defend their own work"
        )

    # After submit, never before: the questions are generated from the final
    # code, and an LLM round-trip inside the coding window would spend a
    # candidate's remaining time on a provider's latency.
    if attempt.get("status") != "submitted":
        raise HTTPException(
            status_code=409, detail="Submit your answers before defending them"
        )

    assessment = await get_repository().get(ASSESSMENTS, attempt.get("assessment_id"))
    if not defence.defence_required((assessment or {}).get("permissions")):
        raise HTTPException(
            status_code=409, detail="This assessment does not include a code defence"
        )
    return attempt, assessment


def _grade_one(question_text: str, answer_text: str, code: str, language: str):
    """Grade one spoken-or-typed explanation against the code it explains.

    Supplying reference_code is what turns on the grounding dimension, which
    is the whole measurement: a fluent, technically sound description of code
    that is not the code in front of us is exactly what someone who had an
    agent write it and never read it produces.
    """
    result = evaluate_response(
        session_id="defence",
        question_id="defence",
        question_text=question_text,
        answer_text=answer_text,
        interview_type="technical",
        reference_code=code,
        reference_language=language,
    )
    technical = result.engine("technical")
    grounding = None
    for dimension in (technical.dimensions if technical else []) or []:
        if dimension.dimension == "grounding":
            grounding = dimension
            break
    return (
        technical.score if technical else None,
        grounding.score if grounding else None,
        (technical.feedback if technical else "") or "",
        (grounding.evidence if grounding else []) or [],
    )


def _candidate_view(stored: dict) -> dict:
    """What the candidate is shown about their own defence.

    Their own per-question feedback, which is the half of this they are
    entitled to and the half that is worth anything to them -- being told
    which of your claims did not match your code is the only part of an
    assessment result that teaches you something. No `looking_for`: that is
    the answer key, and it stays on the reviewer's side.
    """
    return {
        "status": stored.get("status"),
        "defence_score": stored.get("defence_score"),
        "grounding_score": stored.get("grounding_score"),
        "asked": stored.get("asked"),
        "answered": stored.get("answered"),
        "late": bool(stored.get("late")),
        "results": [
            {
                "question": r.get("question"),
                "focus": r.get("focus"),
                "answered": r.get("answered"),
                "technical": r.get("technical"),
                "grounding": r.get("grounding"),
                "feedback": r.get("feedback"),
                "contradictions": r.get("contradictions") or [],
            }
            for r in stored.get("results") or []
        ],
    }


@router.post("/attempts/defence/start", response_model=dict)
async def start_defence(
    req: DefenceRequest, user: PublicUser = Depends(get_current_user)
):
    """Questions about the code this candidate just submitted.

    Idempotent. A reload mid-defence returns the same questions and the same
    deadline -- regenerating would hand out a fresh set and a fresh clock to
    anyone who pressed F5 after reading the hard one, which is a reroll
    button disguised as a network hiccup.
    """
    attempt, assessment = await _defence_attempt(req.attempt_id, user)
    stored = attempt.get("defence")

    if isinstance(stored, dict) and stored.get("items"):
        if stored.get("status") != "pending":
            raise HTTPException(
                status_code=409, detail="This defence has already been completed"
            )
        return {
            "status": "pending",
            "questions": defence.public_questions(stored),
            "expires_at": stored.get("expires_at"),
            "seconds_remaining": seconds_remaining(stored.get("expires_at")),
            "used_fallback_questions": bool(stored.get("used_fallback_questions")),
        }

    now = utc_now()
    expires = now + timedelta(seconds=defence.DEFENCE_WINDOW_SECONDS)
    # Scored answers, not the live payload: _finalise stored whichever of the
    # submission and the last autosave was actually marked, and the defence
    # has to ask about the code that was scored.
    with LLM_GATE:
        plan = defence.build_plan(
            assessment,
            attempt.get("answers") or [],
            generate=generate_defence_questions,
            now_iso=iso(now),
            expires_iso=iso(expires),
        )

    if plan is None:
        # Nothing substantial enough to ask about -- an MCQ-only assessment,
        # or coding answers left near-empty. Recorded rather than left blank,
        # so the panel can say "nothing to defend" instead of "pending"
        # forever on an attempt nobody will ever come back to.
        await get_repository().update(
            ATTEMPTS,
            req.attempt_id,
            {"defence": {"status": "not_applicable", "generated_at": iso(now)}},
        )
        return {"status": "not_applicable", "questions": []}

    await get_repository().update(ATTEMPTS, req.attempt_id, {"defence": plan})
    logger.info(
        "Defence generated for attempt %s: %d questions across %d answers",
        req.attempt_id,
        sum(len(i["questions"]) for i in plan["items"]),
        len(plan["items"]),
    )
    return {
        "status": "pending",
        "questions": defence.public_questions(plan),
        "expires_at": plan["expires_at"],
        "seconds_remaining": seconds_remaining(plan["expires_at"], now),
        "used_fallback_questions": plan["used_fallback_questions"],
    }


@router.post("/attempts/defence/submit", response_model=dict)
async def submit_defence(
    req: DefenceSubmitRequest, user: PublicUser = Depends(get_current_user)
):
    """Grade the candidate's explanations against the code they explain.

    A late submission is graded and flagged, not rejected. Same reasoning as
    the assessment deadline: discarding the work punishes the overrun by far
    more than the overrun is worth, and the reviewer can see the flag.
    """
    attempt, _ = await _defence_attempt(req.attempt_id, user)
    stored = attempt.get("defence")
    if not isinstance(stored, dict) or not stored.get("items"):
        raise HTTPException(status_code=409, detail="No defence has been started")
    if stored.get("status") != "pending":
        raise HTTPException(
            status_code=409, detail="This defence has already been completed"
        )

    now = utc_now()
    with LLM_GATE:
        graded = defence.grade_plan(
            stored,
            [a.model_dump() for a in req.answers],
            evaluate=_grade_one,
            now_iso=iso(now),
            late=is_past_grace(stored.get("expires_at"), now),
        )

    await get_repository().update(ATTEMPTS, req.attempt_id, {"defence": graded})
    logger.info(
        "Defence graded for attempt %s: %s/100 over %d of %d questions",
        req.attempt_id,
        graded.get("defence_score"),
        graded.get("answered"),
        graded.get("asked"),
    )
    return _candidate_view(graded)


@router.post("/attempts/defence/skip", response_model=dict)
async def skip_defence(
    req: DefenceRequest, user: PublicUser = Depends(get_current_user)
):
    """Record that the candidate chose not to defend their code.

    Explicit, and recorded as its own state. The alternative -- treating a
    closed tab as a skip -- would make a flat battery indistinguishable from
    a refusal, and the panel shows these to a human who is deciding about a
    person.
    """
    attempt, _ = await _defence_attempt(req.attempt_id, user)
    stored = attempt.get("defence")
    if not isinstance(stored, dict) or not stored.get("items"):
        raise HTTPException(status_code=409, detail="No defence has been started")
    if stored.get("status") != "pending":
        raise HTTPException(
            status_code=409, detail="This defence has already been completed"
        )

    skipped = defence.mark_skipped(stored, now_iso=iso(utc_now()))
    await get_repository().update(ATTEMPTS, req.attempt_id, {"defence": skipped})
    return {"status": "skipped"}


# =============================================================================
# Maintenance
# =============================================================================

def _policy() -> retention.Policy:
    return retention.Policy(
        attempts_days=settings.retention_attempts_days,
        audit_days=settings.retention_audit_days,
        invites_days=settings.retention_invites_days,
        undecided_grace_days=settings.retention_undecided_grace_days,
    )


def _require_cron(x_cron_secret: str) -> None:
    """Shared by both sweeps: fail closed, compare in constant time."""
    configured = settings.cron_secret
    if not configured:
        raise HTTPException(
            status_code=503,
            detail="Maintenance endpoints are disabled: CRON_SECRET is not set.",
        )
    if not _secrets.compare_digest(x_cron_secret or "", configured):
        raise HTTPException(status_code=401, detail="Bad cron secret")


@router.post("/internal/cron/retention")
async def enforce_retention(
    dry_run: bool = True,
    limit: int = retention.DEFAULT_BATCH,
    x_cron_secret: str = Header(default=""),
):
    """Delete records whose retention window has passed.

    **Dry run by default.** Deleting is irreversible and this is reachable by
    a cron somebody configured once months ago, so the destructive path has
    to be asked for in words: `?dry_run=false`.

    Does nothing at all unless a window is configured. An unset window means
    keep for ever, which is how every deployment behaves until somebody
    decides otherwise -- see db/retention.py for why there is no default.

    Only relevant since Supabase: before that, Render's disk was ephemeral
    and the platform forgot everything on each redeploy.
    """
    _require_cron(x_cron_secret)

    policy = _policy()
    repo = get_repository()
    batch = retention.clamp_batch(limit)

    if not policy.configured:
        return {
            "status": "not_configured",
            "policy": policy.to_dict(),
            "detail": (
                "No retention window is set, so nothing ages out. Set "
                "RETENTION_ATTEMPTS_DAYS, RETENTION_AUDIT_DAYS or "
                "RETENTION_INVITES_DAYS to enable it."
            ),
        }

    verdicts: list[retention.Verdict] = []

    # --- attempts, with everything keyed to them ---------------------------
    if policy.window_for("attempts"):
        for attempt in await repo.find(ATTEMPTS):
            attempt_id = attempt.get("id")
            decision = await repo.get(DECISIONS, attempt_id) if attempt_id else None
            decided = bool(
                (decision or {}).get("verdict")
                and (decision or {}).get("verdict") != "pending"
            )
            verdict = retention.plan_attempt(
                attempt, policy=policy, decided=decided, now=utc_now()
            )
            if verdict.delete:
                # Enumerated BEFORE anything is removed, so a dry run reports
                # the true blast radius rather than the parent alone.
                for collection in (EVENTS, INTERACTIONS, REVIEWS, RECORDINGS):
                    for row in await repo.find(collection, where={"attempt_id": attempt_id}):
                        verdict.dependents.append({"collection": collection, "id": row["id"]})
                if decision:
                    verdict.dependents.append({"collection": DECISIONS, "id": decision["id"]})
            verdicts.append(verdict)

    # --- rows that age from their own timestamp ----------------------------
    for collection in (AUDIT_LOG, ORG_INVITES):
        if not policy.window_for(collection):
            continue
        for row in await repo.find(collection):
            verdicts.append(
                retention.plan_row(collection, row, policy=policy, now=utc_now())
            )

    due = [v for v in verdicts if v.delete][:batch]
    deleted = {"rows": 0, "dependents": 0}
    failures: list[dict] = []

    if not dry_run:
        for verdict in due:
            try:
                # Dependents first: a parent removed before its children
                # leaves rows keyed to an id that no longer resolves, which
                # nobody can reach, export or ever delete.
                for dependent in verdict.dependents:
                    if dependent["collection"] == RECORDINGS:
                        # The row is a pointer; the audio is the thing.
                        # Removing the row alone would strand a recording
                        # of a person in the bucket with nothing left that
                        # knows its key. Object first, so a store failure
                        # leaves the pointer for the next sweep.
                        await recordings.purge_object(dependent["id"])
                    await repo.delete(dependent["collection"], dependent["id"])
                    deleted["dependents"] += 1
                await repo.delete(verdict.collection, verdict.id)
                deleted["rows"] += 1
            except Exception as exc:  # noqa: BLE001
                # One bad row must not strand the rest. The next run retries
                # it, and the report says it was left behind.
                logger.exception("retention: could not delete %s", verdict.collection)
                failures.append({"collection": verdict.collection,
                                 "error": type(exc).__name__})

    return {
        "status": "dry_run" if dry_run else "swept",
        "policy": policy.to_dict(),
        "summary": retention.summarise(verdicts),
        "batch": batch,
        "selected": [v.to_dict() for v in due],
        "deleted": deleted,
        "failures": failures,
        # Due BEYOND this batch, so an operator knows whether to run again
        # rather than assuming one call finished the job.
        "remaining": max(0, len([v for v in verdicts if v.delete]) - len(due)),
    }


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
