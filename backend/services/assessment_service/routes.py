"""
Assessment Service API Routes - Employer "Assessment Studio" (Phase 10).
Location: backend/services/assessment_service/routes.py

All endpoints are org-scoped: an employer only ever sees/edits assessments,
assignments, and templates belonging to their own organization. This enforces
the data-isolation requirement (question banks & results are private per org
and never reusable in the candidate mock portal).
"""

from __future__ import annotations

import logging
from typing import List, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from db import get_repository
from models.platform_schemas import (
    Assessment,
    BankQuestion,
    AssessmentAssignment,
    AssessmentQuestion,
    AssessmentSection,
    AssessmentStatus,
    AssessmentTemplate,
    PublicUser,
    QuestionType,
    ScoringMode,
)
from models.schemas import DifficultyLevel, InterviewType, QuestionRequest
from services.assessment_service import question_bank as bank
from services.comms_service import audit
from services.assessment_service.starters import (
    get_starter,
    is_starter,
    starters_for,
)
from services.auth_service.dependencies import get_employer_user

logger = logging.getLogger(__name__)

router = APIRouter()

ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
#: Read only to refuse a delete that would orphan them; this service does
#: not otherwise own attempts.
ATTEMPTS = "attempts"
TEMPLATES = "assessment_templates"
BANK = "question_bank"
USERS = "users"


# =============================================================================
# Request models
# =============================================================================

class CreateAssessmentRequest(BaseModel):
    title: str
    description: Optional[str] = None
    job_description: Optional[str] = None


class UpdateAssessmentRequest(BaseModel):
    """What an author may change about an assessment.

    Every author-settable field on `Assessment` has to appear here. Pydantic
    ignores an unknown key rather than refusing it, so a field missing from
    this model is not an error anybody sees -- the PATCH returns 200, the
    response carries the old value, and the control in the builder springs
    back. `blind_review` shipped that way and the toggle did nothing.

    `tests/test_assessment_patch.py` compares this model against
    `Assessment` and fails when the two drift, because noticing by hand is
    what did not happen twice.
    """

    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[AssessmentStatus] = None
    sections: Optional[List[AssessmentSection]] = None
    permissions: Optional[dict] = None
    setup_guides: Optional[list] = None
    job_description: Optional[str] = None
    #: How long a candidate gets. Absent here since the field was added, so
    #: an author could never change it from the builder.
    duration_min: Optional[int] = None
    #: What a reviewer's scorecard asks about.
    scorecard_criteria: Optional[List[str]] = None
    #: Hide the candidate's name until a reviewer files their own review.
    blind_review: Optional[bool] = None


class GenerateFromJDRequest(BaseModel):
    job_description: str
    interview_type: InterviewType = InterviewType.TECHNICAL
    difficulty: DifficultyLevel = DifficultyLevel.MEDIUM
    num_questions: int = 5
    section_title: Optional[str] = None
    use_culture_grounding: bool = False  # Phase 12: ground in org culture


class AssignRequest(BaseModel):
    candidate_usernames: List[str]
    due_at: Optional[str] = None


class SaveTemplateRequest(BaseModel):
    name: str
    description: Optional[str] = None


# =============================================================================
# Helpers
# =============================================================================

async def _owned_assessment(assessment_id: str, user: PublicUser) -> dict:
    repo = get_repository()
    doc = await repo.get(ASSESSMENTS, assessment_id)
    if not doc or doc.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Assessment not found")
    return doc


_INTERVIEW_TO_QTYPE = {
    InterviewType.OA: QuestionType.CODING,
    InterviewType.TECHNICAL: QuestionType.VIDEO_ANSWER,
    InterviewType.SYSTEM_DESIGN: QuestionType.SYSTEM_DESIGN,
    InterviewType.BEHAVIORAL: QuestionType.VIDEO_ANSWER,
    InterviewType.MIXED: QuestionType.VIDEO_ANSWER,
}


def _to_assessment_question(gen, interview_type: InterviewType) -> AssessmentQuestion:
    """Map a generated interview question onto an assessment question."""
    qtype = _INTERVIEW_TO_QTYPE.get(interview_type, QuestionType.VIDEO_ANSWER)
    scoring = ScoringMode.AUTO if qtype == QuestionType.CODING else ScoringMode.AI
    return AssessmentQuestion(
        type=qtype,
        prompt=gen.question,
        starter_code=gen.starter_code,
        test_cases=[tc.model_dump() for tc in gen.test_cases] if gen.test_cases else None,
        expected_duration_mins=gen.expected_duration_mins or 5,
        scoring_mode=scoring,
        skill_tags=gen.skill_tags or [],
        evaluation_criteria=gen.evaluation_criteria or [],
    )


# =============================================================================
# Assessment CRUD
# =============================================================================

@router.post("", response_model=Assessment)
async def create_assessment(
    req: CreateAssessmentRequest, user: PublicUser = Depends(get_employer_user)
):
    repo = get_repository()
    assessment = Assessment(
        org_id=user.org_id,
        title=req.title,
        description=req.description,
        job_description=req.job_description,
        created_by=user.id,
    )
    await repo.insert(ASSESSMENTS, assessment.model_dump())
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="assessment.created", target_type="assessment", target_id=assessment.id,
        detail={"title": assessment.title},
    )
    return assessment


@router.get("", response_model=List[Assessment])
async def list_assessments(user: PublicUser = Depends(get_employer_user)):
    repo = get_repository()
    docs = await repo.find(
        ASSESSMENTS, where={"org_id": user.org_id}, order_by="created_at"
    )
    return [Assessment(**d) for d in docs]


@router.get("/{assessment_id}", response_model=Assessment)
async def get_assessment(
    assessment_id: str, user: PublicUser = Depends(get_employer_user)
):
    return Assessment(**await _owned_assessment(assessment_id, user))


@router.patch("/{assessment_id}", response_model=Assessment)
async def update_assessment(
    assessment_id: str,
    req: UpdateAssessmentRequest,
    user: PublicUser = Depends(get_employer_user),
):
    await _owned_assessment(assessment_id, user)
    updates = {k: v for k, v in req.model_dump(exclude_unset=True).items() if v is not None}
    repo = get_repository()
    updated = await repo.update(ASSESSMENTS, assessment_id, updates)

    # Publishing is logged as its own act, because it is the one edit with a
    # consequence outside the builder: an unpublished assessment cannot be
    # assigned to anybody.
    #
    # Field NAMES only. An entry carrying the new `sections` would put the
    # whole question set in the log every time somebody toggled a checkbox.
    action = (
        "assessment.published"
        if updates.get("status") == AssessmentStatus.PUBLISHED.value
        else "assessment.updated"
    )
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action=action, target_type="assessment", target_id=assessment_id,
        detail={"fields": sorted(updates.keys())},
    )
    return Assessment(**updated)


@router.delete("/{assessment_id}")
async def delete_assessment(
    assessment_id: str, user: PublicUser = Depends(get_employer_user)
):
    doc = await _owned_assessment(assessment_id, user)
    repo = get_repository()

    # Refuse once anyone has been assigned it. Deleting the row removed the
    # assessment and nothing else, leaving assignments and attempts pointing
    # at an id that no longer resolves: the candidate's workspace showed a
    # card titled "Assessment", and the recruiter panel loaded an attempt
    # whose questions and scorecard criteria had both vanished.
    #
    # Refusing rather than cascading, for the reason data_rights.py already
    # settled: an attempt is the candidate's record of work they did, and an
    # employer tidying their list is not a reason to erase it. `archived` is
    # the status that exists for "stop using this", and it keeps the history
    # readable.
    assignments = await repo.find(ASSIGNMENTS, where={"assessment_id": assessment_id})
    attempts = await repo.find(ATTEMPTS, where={"assessment_id": assessment_id})
    if assignments or attempts:
        raise HTTPException(
            status_code=409,
            detail=(
                f"This assessment has been assigned to {len(assignments)} "
                f"candidate(s) and has {len(attempts)} attempt(s), so deleting it "
                "would leave their records pointing at nothing. Archive it "
                "instead to stop assigning it while keeping the history."
            ),
        )

    await repo.delete(ASSESSMENTS, assessment_id)
    # The title, because after this the row that held it is gone and an entry
    # naming only a uuid tells a later reader nothing.
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="assessment.deleted", target_type="assessment", target_id=assessment_id,
        detail={"title": doc.get("title")},
    )
    return {"deleted": True, "id": assessment_id}


# =============================================================================
# JD-based question generation (reuses Phase 2 generator)
# =============================================================================

@router.post("/{assessment_id}/generate-from-jd", response_model=Assessment)
async def generate_from_jd(
    assessment_id: str,
    req: GenerateFromJDRequest,
    user: PublicUser = Depends(get_employer_user),
):
    """Auto-draft a section of questions from a JD and append it to the assessment."""
    doc = await _owned_assessment(assessment_id, user)

    from services.question_service.generator import generate_questions

    # Phase 12: optionally enrich the JD with company-culture context so the
    # generated questions align with the org's tone and principles.
    job_description = req.job_description
    if req.use_culture_grounding:
        try:
            from services.culture_service.crawler import CultureStore

            culture_chunks = CultureStore(user.org_id).query(
                req.job_description, k=3
            )
            if culture_chunks:
                context = "\n".join(culture_chunks)[:2000]
                job_description = (
                    f"{req.job_description}\n\n"
                    f"--- COMPANY CULTURE CONTEXT (align question tone/values with this) ---\n"
                    f"{context}"
                )
                logger.info("Grounded JD generation with %d culture chunks", len(culture_chunks))
        except Exception as e:  # noqa: BLE001
            logger.warning("Culture grounding skipped: %s", e)

    try:
        generated = generate_questions(
            QuestionRequest(
                job_description=job_description,
                interview_type=req.interview_type,
                difficulty=req.difficulty,
                num_questions=req.num_questions,
            )
        )
    except Exception as e:  # noqa: BLE001
        logger.error("JD generation failed: %s", e)
        raise HTTPException(status_code=502, detail=f"Question generation failed: {e}")

    section = AssessmentSection(
        title=req.section_title or f"{req.interview_type.value.title()} Questions",
        questions=[_to_assessment_question(g, req.interview_type) for g in generated],
    )

    sections = doc.get("sections", [])
    sections.append(section.model_dump())
    updated = await get_repository().update(
        ASSESSMENTS, assessment_id, {"sections": sections}
    )
    return Assessment(**updated)


# =============================================================================
# Assignment
# =============================================================================

@router.post("/{assessment_id}/assign", response_model=List[AssessmentAssignment])
async def assign_assessment(
    assessment_id: str,
    req: AssignRequest,
    user: PublicUser = Depends(get_employer_user),
):
    """Assign a published assessment to candidate usernames."""
    doc = await _owned_assessment(assessment_id, user)
    if doc.get("status") != AssessmentStatus.PUBLISHED.value:
        raise HTTPException(
            status_code=400, detail="Assessment must be published before assigning"
        )

    repo = get_repository()
    created: List[AssessmentAssignment] = []
    for username in req.candidate_usernames:
        username = username.strip()
        if not username:
            continue
        # Resolve candidate user id if the username exists (optional).
        matches = await repo.find(USERS, where={"username": username})
        candidate_id = matches[0]["id"] if matches else None
        assignment = AssessmentAssignment(
            assessment_id=assessment_id,
            org_id=user.org_id,
            candidate_username=username,
            candidate_user_id=candidate_id,
            due_at=req.due_at,
        )

        # Tell them. Assigning an assessment and never notifying anyone was
        # the defect: this route wrote a row, and /recruiter/send-invite --
        # which does send -- had no caller anywhere in the frontend. A
        # candidate found out by logging in and looking, if they thought to.
        #
        # Blocking SMTP inside the loop is deliberate and bounded: with no
        # SMTP configured this is a log call, and with it configured a batch
        # is a handful of candidates. An outbox would be the answer at a size
        # this deployment does not have.
        from config.settings import settings as _settings
        from services.comms_service.mailer import send_assessment_invite

        candidate_email = matches[0].get("email") if matches else None
        outcome = send_assessment_invite(
            candidate_email=candidate_email,
            candidate_name=(matches[0].get("full_name") if matches else "") or username,
            assessment_title=doc.get("title", "Assessment"),
            base_url=_settings.app_base_url,
            assignment_id=assignment.id,
        )
        assignment.invite_status = outcome["status"]

        await repo.insert(ASSIGNMENTS, assignment.model_dump())
        created.append(assignment)
    # One entry for the batch, with a count. Twelve entries for one click
    # would bury everything else in the log, and the act was one act.
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="assessment.assigned", target_type="assessment", target_id=assessment_id,
        detail={
            "candidates": len(created),
            # Counted, not listed: a username is an identifier a deletion
            # request has to be able to reach, and data_rights.py set the rule
            # that an audit line must not reintroduce one.
            "not_emailed": sum(
                1 for a in created if a.invite_status == "no_account"
            ),
        },
    )
    return created


@router.post("/{assessment_id}/assignments/{assignment_id}/resend")
async def resend_invite(
    assessment_id: str,
    assignment_id: str,
    user: PublicUser = Depends(get_employer_user),
):
    """Send the invite for one assignment again.

    By assignment id rather than by email address. The employer is entitled
    to know who they invited, but the browser does not need a candidate's
    address in order to ask for a resend -- resolving it here keeps it out of
    a response, a log and anyone's devtools.

    The common case this exists for is the one the invite work created:
    assigning a username nobody had registered records `no_account`, and once
    that person signs up there needs to be a way to actually tell them.
    """
    doc = await _owned_assessment(assessment_id, user)
    repo = get_repository()

    assignment = await repo.get(ASSIGNMENTS, assignment_id)
    if not assignment or assignment.get("assessment_id") != assessment_id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if assignment.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Assignment not found")

    from config.settings import settings as _settings
    from services.comms_service.mailer import send_assessment_invite

    candidate_email = None
    username = assignment.get("candidate_username") or ""
    matches = await repo.find(USERS, where={"username": username})
    if matches:
        candidate_email = matches[0].get("email")

    outcome = send_assessment_invite(
        candidate_email=candidate_email,
        candidate_name=(matches[0].get("full_name") if matches else "") or username,
        assessment_title=doc.get("title", "Assessment"),
        base_url=_settings.app_base_url,
        assignment_id=assignment_id,
    )
    # Recorded, not just returned: the panel reads this to show who has still
    # never been reached, which is the whole reason the field exists.
    await repo.update(ASSIGNMENTS, assignment_id, {"invite_status": outcome["status"]})

    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="invite.resent", target_type="assessment", target_id=assessment_id,
        detail={"delivered": outcome["status"]},
    )
    return {"invite_status": outcome["status"]}


@router.get("/{assessment_id}/assignments", response_model=List[AssessmentAssignment])
async def list_assignments(
    assessment_id: str, user: PublicUser = Depends(get_employer_user)
):
    await _owned_assessment(assessment_id, user)
    repo = get_repository()
    docs = await repo.find(
        ASSIGNMENTS,
        where={"assessment_id": assessment_id, "org_id": user.org_id},
        order_by="invited_at",
    )
    return [AssessmentAssignment(**d) for d in docs]


# =============================================================================
# Templates (Phase 13E - role-based reusable flows)
# =============================================================================

@router.post("/{assessment_id}/save-as-template", response_model=AssessmentTemplate)
async def save_as_template(
    assessment_id: str,
    req: SaveTemplateRequest,
    user: PublicUser = Depends(get_employer_user),
):
    doc = await _owned_assessment(assessment_id, user)
    template = AssessmentTemplate(
        org_id=user.org_id,
        name=req.name,
        description=req.description,
        sections=[AssessmentSection(**s) for s in doc.get("sections", [])],
        permissions=doc.get("permissions", {}),
    )
    repo = get_repository()
    await repo.insert(TEMPLATES, template.model_dump())
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="template.saved", target_type="template", target_id=template.id,
        detail={"name": template.name},
    )
    return template


@router.get("/templates/list", response_model=List[AssessmentTemplate])
async def list_templates(user: PublicUser = Depends(get_employer_user)):
    """The built-in starters, then this org's own saved templates.

    Built-ins come first and always exist. Without them a new organisation
    saw an empty list, which meant the AI-assisted format -- the thing this
    product does that others do not -- was reachable only by an author who
    already knew to enable allow_ai_assistant, add a coding question, and
    understand what pairing it with the defence grader buys them.
    """
    repo = get_repository()
    docs = await repo.find(TEMPLATES, where={"org_id": user.org_id}, order_by="created_at")
    saved = [AssessmentTemplate(**d) for d in docs]
    return [AssessmentTemplate(**t) for t in starters_for(user.org_id)] + saved


@router.post("/from-template/{template_id}", response_model=Assessment)
async def create_from_template(
    template_id: str, user: PublicUser = Depends(get_employer_user)
):
    repo = get_repository()
    # A built-in resolves from code; anything else from this org's rows.
    # Checked first so a starter id can never be confused with a stored one
    # -- the `starter:` prefix cannot collide with a UUID.
    tmpl = get_starter(template_id) if is_starter(template_id) else await repo.get(
        TEMPLATES, template_id
    )
    if not tmpl or (not is_starter(template_id) and tmpl.get("org_id") != user.org_id):
        raise HTTPException(status_code=404, detail="Template not found")
    assessment = Assessment(
        org_id=user.org_id,
        title=f"{tmpl['name']} (from template)",
        description=tmpl.get("description"),
        sections=[AssessmentSection(**s) for s in tmpl.get("sections", [])],
        permissions=tmpl.get("permissions", {}),
        template_id=template_id,
        created_by=user.id,
    )
    await repo.insert(ASSESSMENTS, assessment.model_dump())
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="assessment.created", target_type="assessment", target_id=assessment.id,
        detail={"title": assessment.title, "from_template": template_id},
    )
    return assessment


# =============================================================================
# Question bank
# =============================================================================

class SaveToBankRequest(BaseModel):
    """Put a question into the library, from the builder or from scratch."""

    title: str
    type: QuestionType
    prompt: str
    difficulty: Optional[str] = None
    tags: List[str] = []
    options: Optional[List[dict]] = None
    starter_code: Optional[dict] = None
    test_cases: Optional[List[dict]] = None
    expected_duration_mins: int = 20
    scoring_mode: ScoringMode = ScoringMode.MANUAL
    max_score: float = 10.0
    skill_tags: List[str] = []
    evaluation_criteria: List[str] = []


class AddFromBankRequest(BaseModel):
    """Copy a bank question into an assessment."""

    question_id: str
    #: Which section to add it to. A new one is created when absent, which is
    #: what an empty assessment needs and what an author adding their first
    #: question from the bank almost always means.
    section_id: Optional[str] = None
    section_title: str = "Questions"


@router.get("/bank/list")
async def list_bank(
    q: Optional[str] = None,
    tags: Optional[str] = None,
    difficulty: Optional[str] = None,
    type: Optional[str] = None,
    user: PublicUser = Depends(get_employer_user),
):
    """The built-in questions, then this org's own, filtered.

    Built-ins come first and always exist, for the reason the starter
    templates do: a library that starts empty is one nobody opens twice.
    """
    repo = get_repository()
    saved = await repo.find(BANK, where={"org_id": user.org_id}, order_by="created_at")
    entries = bank.builtins_for(user.org_id) + list(saved)

    filtered = [
        e
        for e in entries
        if bank.matches(
            e,
            query=q or "",
            tags=[t for t in (tags or "").split(",") if t.strip()],
            difficulty=bank.clean_difficulty(difficulty),
            qtype=type or None,
        )
    ]
    return {
        "questions": filtered,
        # Every tag in the WHOLE bank, not just the filtered slice: a tag
        # list that shrinks as you filter cannot be used to widen a search
        # that has gone too narrow.
        "tags": bank.all_tags(entries),
        "total": len(entries),
    }


@router.post("/bank", response_model=BankQuestion)
async def save_to_bank(
    req: SaveToBankRequest, user: PublicUser = Depends(get_employer_user)
):
    """Save a question into this org's library."""
    title = (req.title or "").strip()[: bank.MAX_TITLE_CHARS]
    if not title:
        raise HTTPException(status_code=400, detail="A bank question needs a title")

    entry = BankQuestion(
        org_id=user.org_id,
        title=title,
        difficulty=bank.clean_difficulty(req.difficulty),
        tags=bank.clean_tags(req.tags),
        type=req.type,
        prompt=req.prompt,
        options=req.options,
        starter_code=req.starter_code,
        test_cases=req.test_cases,
        expected_duration_mins=req.expected_duration_mins,
        scoring_mode=req.scoring_mode,
        max_score=req.max_score,
        skill_tags=req.skill_tags,
        evaluation_criteria=req.evaluation_criteria,
        created_by=user.id,
    )
    repo = get_repository()
    await repo.insert(BANK, entry.model_dump())
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="bank.saved", target_type="bank_question", target_id=entry.id,
        detail={"title": entry.title},
    )
    return entry


@router.delete("/bank/{question_id}")
async def delete_from_bank(
    question_id: str, user: PublicUser = Depends(get_employer_user)
):
    """Remove one of this org's own questions from the library."""
    if bank.is_builtin(question_id):
        # Built-ins are not rows, so there is nothing to delete -- and an
        # org that could delete one would see a different library from
        # every other org for no reason it chose.
        raise HTTPException(
            status_code=400, detail="Built-in questions cannot be deleted"
        )
    repo = get_repository()
    doc = await repo.get(BANK, question_id)
    if not doc or doc.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Question not found")
    await repo.delete(BANK, question_id)
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="bank.deleted", target_type="bank_question", target_id=question_id,
        detail={"title": doc.get("title")},
    )
    return {"deleted": question_id}


@router.post("/{assessment_id}/add-from-bank", response_model=Assessment)
async def add_from_bank(
    assessment_id: str,
    req: AddFromBankRequest,
    user: PublicUser = Depends(get_employer_user),
):
    """Copy a bank question into an assessment.

    A copy with a fresh id, deliberately. Editing the bank entry afterwards
    does not reach back into assessments already built from it, and an
    assessment already sent to candidates must not change underneath them
    because somebody tidied up the library.
    """
    doc = await _owned_assessment(assessment_id, user)
    repo = get_repository()

    entry = bank.get_builtin(req.question_id)
    if entry is None:
        entry = await repo.get(BANK, req.question_id)
        if not entry or entry.get("org_id") != user.org_id:
            raise HTTPException(status_code=404, detail="Question not found")

    question = bank.to_question(entry, question_id=str(uuid4()))

    sections = [dict(s) for s in doc.get("sections", [])]
    target = next((s for s in sections if s["id"] == req.section_id), None)
    if target is None:
        target = {"id": str(uuid4()), "title": req.section_title, "questions": []}
        sections.append(target)
    target["questions"] = [*target.get("questions", []), question]

    updated = await repo.update(ASSESSMENTS, assessment_id, {"sections": sections})
    return Assessment(**updated)


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "assessment"}
