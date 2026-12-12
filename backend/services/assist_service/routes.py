"""
The in-IDE assistant, and the record of how it was used.
Location: backend/services/assist_service/routes.py

Beta. Three modes (ask / plan / agent), enforced in code rather than by
asking the model nicely, and every turn recorded against the session so a
reviewer can see what help was taken.

The pairing that makes this worth building: this codebase already grades a
spoken defence AGAINST the submitted source. Permitting an agent and then
asking the candidate to account for what it wrote is a measurement. Usage
visibility on its own only says help was used.

Everything the candidate sends is untrusted and fenced: their message, their
code, and the problem statement. Their message is the obvious injection
vector -- they are typing into a prompt by design -- and their code is the
better hiding place, because code is expected to contain braces, quotes and
the word "ignore".
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from db import get_repository
from models.platform_schemas import PublicUser
from services.assist_service import modes as assist_modes
from services.assist_service.attribution import attribute
from services.assist_service.summary import summarise_attempt
from services.auth_service.dependencies import get_current_user
from services.proctoring_service.ownership import owned_attempt
from utils.concurrency import LLM_GATE
from utils.errors import internal_error
from utils.llm_client import get_llm_client
from utils.untrusted_text import wrap_untrusted

logger = logging.getLogger(__name__)

router = APIRouter()

INTERACTIONS = "ai_interactions"
ASSESSMENTS = "assessments"

MAX_MESSAGE_CHARS = 4000
MAX_CODE_CHARS = 8000
MAX_STATEMENT_CHARS = 2000
#: Turns kept per session. A cap exists because this lands in a free-tier
#: database and an assistant transcript is the easiest thing here to run away
#: with; past this the candidate is told to carry on without a record rather
#: than silently losing the earlier turns, which are the ones a reviewer
#: most wants.
MAX_TURNS_PER_SESSION = 60


class AssistRequest(BaseModel):
    session_id: str = Field(..., max_length=128)
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_CHARS)
    mode: str = Field(assist_modes.DEFAULT_MODE, max_length=16)
    question_id: Optional[str] = Field(None, max_length=128)
    # Set when this is an employer assessment rather than self-practice.
    # Stored alongside session_id rather than overloading it: the recruiter
    # panel looks up by attempt, and a field that means "session, except
    # when it means attempt" is the kind of thing that reads fine today and
    # mis-joins quietly in six months.
    attempt_id: Optional[str] = Field(None, max_length=128)
    code: Optional[str] = Field(None, max_length=50_000)
    language: str = Field("python", max_length=32)
    problem_statement: Optional[str] = Field(None, max_length=10_000)


class AssistResponse(BaseModel):
    reply: str
    mode: str
    #: True when the mode stripped code from the reply. Surfaced to the
    #: candidate so a redaction never looks like the model being unhelpful.
    redacted: bool
    turn: int
    recorded: bool


@router.get("/modes")
async def list_modes():
    """The modes and what each will and will not do.

    Public and unauthenticated: a candidate should be able to read the terms
    of the help on offer before an assessment starts, not discover them by
    being refused mid-question.
    """
    return {"modes": assist_modes.describe_all(), "default": assist_modes.DEFAULT_MODE}


@router.post("", response_model=AssistResponse)
async def assist(req: AssistRequest, user: PublicUser = Depends(get_current_user)):
    """One assistant turn, logged."""
    mode = assist_modes.resolve(req.mode)
    repo = get_repository()

    try:
        prior = await repo.find(INTERACTIONS, where={"session_id": req.session_id})
    except Exception:  # noqa: BLE001
        # A logging failure must not cost the candidate their help. It does
        # cost the record, which the response reports honestly via `recorded`.
        logger.exception("Could not read the assistant log for %s", req.session_id)
        prior = []

    if len(prior) >= MAX_TURNS_PER_SESSION:
        raise HTTPException(
            status_code=429,
            detail=(
                "You have reached the assistant limit for this session. "
                "The assessment continues without it."
            ),
        )

    blocks = [wrap_untrusted("THE CANDIDATE'S MESSAGE", req.message, MAX_MESSAGE_CHARS)]
    if req.problem_statement:
        blocks.insert(
            0, wrap_untrusted("THE PROBLEM THEY ARE WORKING ON", req.problem_statement, MAX_STATEMENT_CHARS)
        )
    if req.code:
        blocks.insert(
            len(blocks) - 1,
            wrap_untrusted(
                f"THEIR CURRENT {req.language.upper()} CODE", req.code, MAX_CODE_CHARS
            ),
        )
    prompt = "\n\n".join(blocks)

    try:
        with LLM_GATE:
            raw = get_llm_client().generate(
                prompt=prompt,
                system_prompt=mode.system_prompt,
                temperature=0.3,
                max_tokens=1024,
            )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("Assistant call failed: %s", exc)
        raise internal_error(exc, "The assistant is unavailable")

    reply, removed = assist_modes.redact(mode, raw or "")

    recorded = True
    try:
        await repo.insert(
            INTERACTIONS,
            {
                # Both repositories refuse a document without an id, and the
                # route caught the resulting ValueError and reported
                # recorded=False. The flag told the truth and the feature was
                # broken: every assistant turn in production went unlogged,
                # which is the one thing this whole feature is for. Every
                # other collection gets an id from a Pydantic default_factory;
                # this one is a plain dict and had none.
                "id": str(uuid4()),
                "session_id": req.session_id,
                "attempt_id": req.attempt_id,
                "question_id": req.question_id,
                "candidate_user_id": user.id,
                "candidate_username": user.username,
                "mode": mode.key,
                "message": req.message[:MAX_MESSAGE_CHARS],
                "reply": reply[:8000],
                "redactions": removed,
                "turn": len(prior) + 1,
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("Could not record an assistant turn for %s", req.session_id)
        recorded = False

    return AssistResponse(
        reply=reply,
        mode=mode.key,
        redacted=removed > 0,
        turn=len(prior) + 1,
        recorded=recorded,
    )


@router.get("/usage/{session_id}")
async def usage(
    session_id: str,
    user: PublicUser = Depends(get_current_user),
):
    """How the assistant was used in one session.

    Readable by the candidate who used it and by an employer. There is
    nothing here the candidate did not themselves write or read, and showing
    them their own record is the honest counterpart to showing it to a
    reviewer -- a surveillance feature people cannot inspect is a different
    product from this one.
    """
    repo = get_repository()
    try:
        turns = await repo.find(INTERACTIONS, where={"session_id": session_id})
    except Exception as exc:  # noqa: BLE001
        raise internal_error(exc, "Could not read the assistant log")

    if user.role == "candidate":
        mine = [
            t for t in turns
            if t.get("candidate_user_id") == user.id
            or t.get("candidate_username") == user.username
        ]
        if turns and not mine:
            raise HTTPException(status_code=403, detail="Not your session")
        turns = mine

    turns.sort(key=lambda t: t.get("turn") or 0)
    by_mode: Dict[str, int] = {}
    redactions = 0
    for t in turns:
        by_mode[t.get("mode", "ask")] = by_mode.get(t.get("mode", "ask"), 0) + 1
        redactions += int(t.get("redactions") or 0)

    return {
        "session_id": session_id,
        "total_turns": len(turns),
        "by_mode": by_mode,
        # Redactions in a non-writing mode are attempts to get code out of a
        # mode that will not give it. They failed, which is why this is a
        # count and not a flag -- but a reviewer should see the attempt.
        "redactions": redactions,
        "turns": [
            {
                "turn": t.get("turn"),
                "mode": t.get("mode"),
                "question_id": t.get("question_id"),
                "message": t.get("message"),
                "reply": t.get("reply"),
                "redactions": t.get("redactions", 0),
            }
            for t in turns
        ],
    }


class AttributionRequest(BaseModel):
    session_id: str = Field(..., max_length=128)
    submitted_code: str = Field(..., max_length=50_000)
    question_id: Optional[str] = Field(None, max_length=128)


@router.post("/attribution")
async def code_attribution(
    req: AttributionRequest, user: PublicUser = Depends(get_current_user)
):
    """How much of a submission also appears in agent output.

    A share, not a verdict. See attribution.py for what this measure cannot
    tell you -- it is deliberately dumb so a reviewer can audit it, and it
    cannot distinguish someone who read and understood the agent's code from
    someone who pasted it blind. That distinction is what the defence grader
    is for.
    """
    repo = get_repository()
    try:
        turns = await repo.find(INTERACTIONS, where={"session_id": req.session_id})
    except Exception as exc:  # noqa: BLE001
        raise internal_error(exc, "Could not read the assistant log")

    if user.role == "candidate":
        turns = [
            t for t in turns
            if t.get("candidate_user_id") == user.id
            or t.get("candidate_username") == user.username
        ]

    replies: List[Any] = [
        t.get("reply", "")
        for t in turns
        if t.get("mode") == "agent"
        and (req.question_id is None or t.get("question_id") == req.question_id)
    ]

    return attribute(req.submitted_code, replies).to_dict()


@router.get("/attempt/{attempt_id}")
async def attempt_usage(
    attempt_id: str, user: PublicUser = Depends(get_current_user)
):
    """Assistant use and per-question code attribution for one attempt.

    The same object the recruiter panel is given, served to the candidate
    about themselves. Not a courtesy: the number here is shown to someone
    deciding whether to hire them, derived from a measure that cannot
    distinguish reading the agent's code from pasting it blind, and the
    candidate is the only person who can say which it was. A share they
    cannot see is a share they cannot answer.

    Only after submission
    ---------------------
    A candidate who can watch the percentage while they work will optimise
    against it, and the optimisation is not "understand the code" -- it is
    rename a variable per line until the overlap stops matching. That would
    degrade the measure for the reviewer and teach the candidate nothing, so
    an attempt still in progress gets a 409 rather than a number.

    Employers reach the same data through /recruiter/candidates/{id}; this
    route accepts them too so the two views cannot drift apart.
    """
    attempt = await owned_attempt(attempt_id, user)

    if user.role == "candidate" and attempt.get("status") != "submitted":
        raise HTTPException(
            status_code=409,
            detail="Attribution is available once the attempt is submitted",
        )

    repo = get_repository()
    try:
        turns = await repo.find(INTERACTIONS, where={"attempt_id": attempt_id})
    except Exception as exc:  # noqa: BLE001
        raise internal_error(exc, "Could not read the assistant log")

    # Whether the assistant was OFFERED comes from the assessment, not from
    # whether turns exist. Inferring it from the log collapses "we were not
    # recording" into "they declined help", and those read oppositely: the
    # second is a point in the candidate's favour and should be said out
    # loud. If the assessment is gone, fall back to inferring -- a wrong
    # "not available" is the conservative wrong answer.
    offered: Optional[bool] = None
    assessment = await repo.get(ASSESSMENTS, attempt.get("assessment_id"))
    if assessment:
        offered = bool(
            (assessment.get("permissions") or {}).get("allow_ai_assistant")
        )

    return summarise_attempt(attempt, turns, assistant_offered=offered)


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "assist", "modes": list(assist_modes.MODES)}
