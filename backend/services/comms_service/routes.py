"""
Recruiter Decision Panel + Comms API Routes (Phase 13C, 13D).
Location: backend/services/comms_service/routes.py

Employer-facing: review candidate attempts (scores + proctoring flags), record
a verdict, and optionally fire an automated email (advance / reject / schedule).
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr

from db import get_repository
from models.platform_schemas import (
    DecisionRequest,
    PublicUser,
    RecruiterVerdict,
    ReviewRequest,
)
from services.auth_service.dependencies import get_employer_user
from services.assist_service.summary import summarise_attempt
from services.proctoring_service import attempt_defence as defence
from services.proctoring_service import similarity as sim
from services.proctoring_service.suspicion import score_integrity
from services.proctoring_service.timing import iso, utc_now
from services.comms_service import audit
from services.comms_service import benchmark as bench
from services.comms_service import blinding
from services.comms_service import insights
from services.comms_service import scorecards
from services.comms_service.mailer import (
    result_email,
    send_email,
)

logger = logging.getLogger(__name__)

router = APIRouter()

ATTEMPTS = "attempts"
ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
EVENTS = "proctoring_events"
DECISIONS = "decisions"
REVIEWS = "reviews"
INTERACTIONS = "ai_interactions"
USERS = "users"


class SendInviteRequest(BaseModel):
    candidate_email: EmailStr
    candidate_name: str
    assessment_id: str
    assignment_id: Optional[str] = None


# =============================================================================
# Recruiter Decision Panel
# =============================================================================

def _starters_of(assessment: Optional[dict]) -> dict:
    """question_id -> the starter code the employer supplied, if any.

    Subtracted from every submission before anything is compared. Without
    it the employer who wrote the most scaffolding sees the most collusion.
    """
    out = {}
    for section in (assessment or {}).get("sections") or []:
        for question in section.get("questions") or []:
            starter = question.get("starter_code") or {}
            if isinstance(starter, dict) and starter:
                # Whichever language the author wrote one in; they are the
                # same program and the tokeniser normalises most of the
                # difference anyway.
                out[question.get("id")] = next(iter(starter.values()))
    return out


def _coding_submissions(attempts, assistant_available: bool):
    """Every submitted coding answer across a cohort, as comparable units."""
    out = []
    for attempt in attempts:
        for answer in attempt.get("answers") or []:
            if not isinstance(answer, dict):
                continue
            code = (answer.get("code") or "").strip()
            if not code:
                continue
            out.append(
                sim.Submission(
                    attempt_id=attempt["id"],
                    question_id=answer.get("question_id"),
                    code=code,
                    language=answer.get("language") or "python",
                    assistant_available=assistant_available,
                )
            )
    return out


def _cohort_similarity(attempts, assessment: Optional[dict]):
    """Compare a whole assessment's submissions against each other.

    Returns None when there is nothing to say -- fewer than two coding
    submissions, or a storage problem. None and "no matches" are different
    answers and the panel renders them differently: one means nobody was
    compared, the other means everybody was and nothing turned up.

    Comparison is per-assessment by nature: two answers to two different
    problems have nothing to say about each other. That is why the panel
    computes this only when it is filtered to one assessment, and not as a
    performance compromise.
    """
    submissions = _coding_submissions(
        attempts, bool(_assistant_offered(assessment))
    )
    if len(submissions) < 2:
        return None
    try:
        return sim.compare_cohort(submissions, _starters_of(assessment))
    except Exception:  # noqa: BLE001
        # A failure here must not take the panel down. It is one column.
        logger.exception("Could not compare submissions for an assessment")
        return None


def _assistant_offered(assessment: Optional[dict]) -> Optional[bool]:
    """Did this assessment offer the assistant?

    None when the assessment cannot be read -- deleted, or a storage error.
    summarise_attempt then infers from the log, which under-reports rather
    than over-claims: an attempt with no turns reads "not available" instead
    of asserting the candidate worked unaided on evidence nobody collected.
    """
    if assessment is None:
        return None
    return bool((assessment.get("permissions") or {}).get("allow_ai_assistant"))


@router.get("/analytics")
async def analytics(
    assessment_id: Optional[str] = None,
    user: PublicUser = Depends(get_employer_user),
):
    """Org-level figures: the funnel, outcomes, scores, integrity, defence.

    Everything this product measures was readable one candidate at a time and
    nowhere in aggregate. `/progress` looks like it answers this and does not
    -- it reads the candidate's own practice sessions out of their browser.

    Three bulk reads plus one per distinct assessment -- never one per
    attempt. The arithmetic and the refusals live in `insights`, which is
    pure and tested on rows alone.
    """
    repo = get_repository()
    where = {"org_id": user.org_id}
    if assessment_id:
        where["assessment_id"] = assessment_id

    attempts = await repo.find(ATTEMPTS, where=where)
    assignments = await repo.find(ASSIGNMENTS, where=where)

    # One read per distinct assessment, not per attempt: a panel of fifty
    # attempts usually spans two or three.
    assessments: dict = {}
    for aid in {a.get("assessment_id") for a in attempts} | (
        {assessment_id} if assessment_id else set()
    ):
        if aid is not None:
            assessments[aid] = await repo.get(ASSESSMENTS, aid)

    # One read, not one per attempt. A decision carries org_id, so the whole
    # org's verdicts come back together and are indexed here; a decision for
    # an assessment outside the filter is simply never looked up.
    decisions = {
        d["attempt_id"]: d
        for d in await repo.find(DECISIONS, where={"org_id": user.org_id})
        if d.get("attempt_id")
    }

    report = insights.build(
        assignments=assignments,
        attempts=attempts,
        assessments=assessments,
        decisions=decisions,
    )
    report["scope"] = {
        "assessment_id": assessment_id,
        "assessment_title": (
            (assessments.get(assessment_id) or {}).get("title") if assessment_id else None
        ),
        # How many assessments these numbers span. An unfiltered page mixing
        # three screens of different difficulty has a median that means less
        # than it looks, and the page says so rather than leaving a reader to
        # work it out.
        "assessments": len([a for a in assessments.values() if a]),
    }
    return report


@router.get("/candidates")
async def list_candidates(
    assessment_id: Optional[str] = None,
    user: PublicUser = Depends(get_employer_user),
):
    """List submitted attempts for the org (optionally filtered by assessment),
    each with score summary + proctoring flags for the decision panel."""
    repo = get_repository()
    where = {"org_id": user.org_id}
    if assessment_id:
        where["assessment_id"] = assessment_id
    attempts = await repo.find(ATTEMPTS, where=where, order_by="submitted_at")

    # Assessments are fetched once and reused: the integrity read needs each
    # attempt's permissions to know which signals could have fired at all,
    # and a panel of fifty attempts usually spans two or three assessments.
    assessment_cache: dict = {}

    # Cross-submission similarity, computed once for the whole cohort.
    #
    # Only when the panel is filtered to one assessment. Not a performance
    # dodge: comparing a candidate's answer to one problem against another
    # candidate's answer to a DIFFERENT problem is meaningless, so an
    # unfiltered panel spanning three assessments has no cohort to compare
    # within. The UI says "pick an assessment" rather than showing a column
    # of dashes that look like clean results.
    cohort = None
    # Where each score sits among the others. Same scoping rule as the
    # similarity pass above and for the same reason: a percentile across two
    # different assessments ranks an answer to one problem against an answer
    # to another, which is arithmetic rather than information.
    #
    # Built before the loop because `assessment_id` is rebound inside it, and
    # because one pass over the list answers every row's question.
    standings = None
    if assessment_id:
        assessment_cache[assessment_id] = await repo.get(ASSESSMENTS, assessment_id)
        cohort = _cohort_similarity(attempts, assessment_cache[assessment_id])
        standings = bench.Cohort(attempts)

    # One read for the whole org's reviews, indexed by attempt. A review
    # carries org_id, so this costs one query however many rows the panel has.
    reviews_by_attempt: dict = {}
    for review in await repo.find(REVIEWS, where={"org_id": user.org_id}):
        reviews_by_attempt.setdefault(review.get("attempt_id"), []).append(review)

    panel = []
    for att in attempts:
        decision = await repo.get(DECISIONS, att["id"])

        assessment_id = att.get("assessment_id")
        if assessment_id not in assessment_cache:
            assessment_cache[assessment_id] = await repo.get(ASSESSMENTS, assessment_id)
        assessment = assessment_cache[assessment_id]

        best_match = cohort.max_for(att["id"]) if cohort else None
        integrity = score_integrity(
            att.get("proctoring_summary", {}),
            (assessment or {}).get("permissions"),
            similarity=best_match.to_dict() if best_match else None,
        )

        # The list view gets the share and nothing else. Per-question
        # attribution re-reads every agent reply, which is fine once in the
        # drawer and wasteful fifty times in a table.
        try:
            turns = await repo.find(INTERACTIONS, where={"attempt_id": att["id"]})
        except Exception:  # noqa: BLE001
            logger.exception("Could not read the assistant log for attempt %s", att["id"])
            turns = []
        # Whether the assistant was OFFERED is a property of the assessment,
        # not of whether the log has entries. Inferring it from the log
        # collapses "nobody was recording" into "they declined the help",
        # and a reviewer reads those oppositely.
        ai_summary = summarise_attempt(
            att, turns, assistant_offered=_assistant_offered(assessment)
        )

        # Blind review: the name is replaced in the RESPONSE, not hidden in
        # the client, and lifts for this reviewer the moment they have filed
        # their own review of this attempt.
        attempt_reviews = reviews_by_attempt.get(att["id"], [])
        row = {
            "attempt_id": att["id"],
            "assessment_id": att["assessment_id"],
            "candidate_username": att.get("candidate_username"),
            "status": att.get("status"),
            "overall_score": att.get("overall_score"),
            "proctoring_summary": att.get("proctoring_summary", {}),
            # The raw counts stay for anything already reading them. The
            # weighted read is what the table should show: summing every
            # event type made a blocked copy worth as much as a second
            # face on camera.
            "integrity": integrity.to_dict(),
            "ai_usage": {
                "available": ai_summary["available"],
                "used": ai_summary["used"],
                "total_turns": ai_summary["total_turns"],
                "overall_agent_share": ai_summary["overall_agent_share"],
                "notable": ai_summary["notable"],
            },
            # How many people have reviewed this, and whether they
            # agree. Counts, never an average -- two advances and a
            # reject is the thing a reviewer needs to see, and a mean
            # of three verdicts is highest exactly when it matters most.
            "review": scorecards.summarise(
                reviews_by_attempt.get(att["id"], []),
                scorecards.criteria_for(assessment),
            ),
            # Where this score sits among everyone who took the same
            # assessment. `compared: false` means there was nobody to
            # compare against -- which a reviewer reads very differently
            # from "compared, and they are middling".
            "benchmark": (
                standings.standing(att) if standings else bench.NOT_COMPARED
            ).to_dict(),
            # None means no comparison was run (an unfiltered panel,
            # or a cohort of one). Absent is not the same as clean.
            "similarity": best_match.to_dict() if best_match else None,
            "compared": cohort is not None,
            # Whether they could account for what they submitted. The
            # column that turns the agent share above from a statistic
            # into a judgement -- reported beside it and never folded
            # into it, because one is a measurement of the code and the
            # other is a measurement of the person.
            "defence": defence.summarise(att, (assessment or {}).get("permissions")),
            "expired": att.get("expired", False),
            "submitted_at": att.get("submitted_at"),
            "verdict": (decision or {}).get("verdict", RecruiterVerdict.PENDING.value),
        }
        panel.append(
            blinding.apply_to_row(
                row,
                blind=blinding.blind_required(assessment),
                reviewed=blinding.reviewed_by(attempt_reviews, user.id),
            )
        )
    return panel


@router.get("/candidates/{attempt_id}")
async def candidate_detail(
    attempt_id: str, user: PublicUser = Depends(get_employer_user)
):
    """Full per-question scoring + proctoring event timeline for one candidate."""
    repo = get_repository()
    att = await repo.get(ATTEMPTS, attempt_id)
    if not att or att.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Attempt not found")
    events = await repo.find(EVENTS, where={"attempt_id": attempt_id}, order_by="at", descending=False)
    assessment = await repo.get(ASSESSMENTS, att["assessment_id"])
    try:
        ai_turns = await repo.find(INTERACTIONS, where={"attempt_id": attempt_id})
    except Exception:  # noqa: BLE001
        # An unreadable assistant log must not take the whole candidate
        # record away from the reviewer. summarise_attempt reports
        # "not available" for an empty list, which is the honest reading
        # when we cannot tell.
        logger.exception("Could not read the assistant log for attempt %s", attempt_id)
        ai_turns = []
    decision = await repo.get(DECISIONS, attempt_id)

    reviews = await repo.find(REVIEWS, where={"attempt_id": attempt_id, "org_id": user.org_id})
    criteria = scorecards.criteria_for(assessment)
    own_review = any(r.get("reviewer_id") == user.id for r in reviews)

    # The drawer compares this attempt against the rest of its assessment.
    # It has to load the cohort to do so -- there is no such thing as the
    # similarity of one submission on its own.
    cohort = None
    # Shared by the similarity pass and the standing below. Initialised out
    # here so a failed load leaves an empty cohort rather than a NameError in
    # the response builder -- the drawer must still open when the comparison
    # cannot be made.
    siblings: list = []
    try:
        # org_id as well as assessment_id. An assessment belongs to one
        # org so this should be redundant -- but a match names the other
        # attempt's id, and a cross-org leak through this column would be
        # a leak through a feature whose whole job is to point at other
        # people's submissions.
        siblings = await repo.find(
            ATTEMPTS,
            where={"assessment_id": att["assessment_id"], "org_id": user.org_id},
        )
        cohort = _cohort_similarity(siblings, assessment)
    except Exception:  # noqa: BLE001
        logger.exception("Could not load the cohort for attempt %s", attempt_id)
    best_match = cohort.max_for(attempt_id) if cohort else None

    blind = blinding.blind_required(assessment) and not own_review
    return {
        # The same replacement the panel row gets, for the same reason. The
        # drawer is where a reviewer spends their attention, so leaving the
        # name here would make the panel's blinding decorative.
        "attempt": (
            {**att, "candidate_username": blinding.pseudonym(att.get("id"))}
            if blind
            else att
        ),
        "blinded": blind,
        "events": events,
        "assessment_title": assessment.get("title") if assessment else None,
        "decision": decision,
        # Carries its own contributions and caveats so the drawer can show
        # what produced the number. A flag with no evidence beside it gets
        # read as a verdict, which is exactly what it is not.
        "integrity": score_integrity(
            att.get("proctoring_summary", {}),
            (assessment or {}).get("permissions"),
            similarity=best_match.to_dict() if best_match else None,
        ).to_dict(),
        # Every reportable match for this attempt, not just the strongest,
        # because a candidate matching three others is a different
        # situation from one matching one.
        "similarity": {
            "compared": cohort is not None,
            "matches": [
                m.to_dict() for m in (cohort.matches if cohort else [])
                if m.attempt_id == attempt_id
            ],
            "cohort_size": cohort.compared if cohort else 0,
            "truncated": bool(cohort and cohort.truncated),
        },
        # The same standing the table shows, plus the shape behind it. A
        # percentile with no distribution under it is a number a reviewer has
        # to take on faith, and the question they are actually asking -- how
        # hard was this assessment -- is answered by the histogram and not by
        # the percentile.
        "benchmark": {
            **bench.Cohort(siblings).standing(att).to_dict(),
            "distribution": bench.distribution(siblings),
        },
        # Assistant use and code attribution. A different question from
        # integrity: not "was anything suspicious" but "how much of this did
        # they write". Using an agent is permitted, so this is a share with
        # its matching lines attached, never a verdict.
        "ai_usage": summarise_attempt(
            att, ai_turns, assistant_offered=_assistant_offered(assessment)
        ),
        # Reviews. `others` is empty until this reviewer has filed their
        # own -- see scorecards.visible_to. The count is always honest, so
        # "nobody else has looked at this" and "two people have and you
        # cannot see them yet" are distinguishable.
        "review": {
            **scorecards.visible_to(reviews, user.id),
            "summary": scorecards.summarise(reviews, criteria) if own_review else None,
            "criteria": criteria,
            "rating_labels": scorecards.RATING_LABELS,
        },
        # The defence, with every question, answer and grounding note. The
        # drawer prints the answers in full: a grounding score with nothing
        # under it is an accusation a reviewer cannot check, and this is the
        # one signal here that is about what a person said rather than what
        # a browser recorded.
        "defence": {
            **defence.summarise(att, (assessment or {}).get("permissions")),
            "results": (att.get("defence") or {}).get("results") or [],
            "expires_at": (att.get("defence") or {}).get("expires_at"),
            "completed_at": (att.get("defence") or {}).get("completed_at"),
        },
    }


@router.post("/decision")
async def record_decision(
    req: DecisionRequest, user: PublicUser = Depends(get_employer_user)
):
    """Record a recruiter verdict; optionally email the candidate."""
    repo = get_repository()
    att = await repo.get(ATTEMPTS, req.attempt_id)
    if not att or att.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Attempt not found")

    decision = {
        "id": req.attempt_id,  # one decision per attempt
        "attempt_id": req.attempt_id,
        "org_id": user.org_id,
        "verdict": req.verdict.value,
        "note": req.note,
        "decided_by": user.id,
        "decided_by_username": user.username,
        # A decision is singular and replaces the last one, which is correct
        # -- but it used to be the ONLY record, so a second recruiter erased
        # the first without trace. The individual opinions now live in
        # `reviews`; this says who made the final call and when.
        "decided_at": iso(utc_now()),
    }
    # upsert, not insert: a recruiter may change their verdict, and the
    # decision id IS the attempt id. insert() hit the primary key on the
    # second write and returned 500 in production while passing locally,
    # because the in-memory repository used to overwrite silently.
    await repo.upsert(DECISIONS, decision)
    # The one act here with a consequence the candidate feels. A decision row
    # is singular and replaces the last one, so without this the only record
    # of a verdict being changed is that it is no longer the old one.
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="decision.recorded", target_type="attempt", target_id=req.attempt_id,
        detail={"verdict": req.verdict.value, "emailed": bool(req.send_email)},
    )

    email_result = None
    if req.send_email:
        assessment = await repo.get(ASSESSMENTS, att["assessment_id"])
        title = assessment.get("title", "Assessment") if assessment else "Assessment"
        candidate_name = att.get("candidate_username", "Candidate")
        # Resolve candidate email if we have a user record.
        email = None
        if att.get("candidate_user_id"):
            cu = await repo.get(USERS, att["candidate_user_id"])
            email = cu.get("email") if cu else None
        if email and req.verdict in (RecruiterVerdict.ADVANCE, RecruiterVerdict.REJECT):
            subject, body = result_email(
                candidate_name, title, advanced=req.verdict == RecruiterVerdict.ADVANCE
            )
            email_result = send_email(email, subject, body)
        else:
            email_result = {"status": "skipped", "reason": "no email or verdict not emailable"}

    # Tell the ATS. After the decision is recorded and audited, never
    # before: a webhook that fails must not lose the verdict, and one that
    # succeeds against an unsaved decision is worse still.
    from services.ats_service import outbound

    assessment_for_ats = await repo.get(ASSESSMENTS, att["assessment_id"])
    candidate_email_for_ats = None
    if att.get("candidate_user_id"):
        cu = await repo.get(USERS, att["candidate_user_id"])
        candidate_email_for_ats = cu.get("email") if cu else None

    ats_result = await outbound.send_decision(
        attempt=att,
        decision=decision,
        assessment_title=(assessment_for_ats or {}).get("title", "Assessment"),
        candidate_email=candidate_email_for_ats,
        overall_score=(att.get("scoring") or {}).get("overall_score"),
    )

    return {"decision": decision, "email": email_result, "ats": ats_result}


@router.post("/review")
async def record_review(
    req: ReviewRequest, user: PublicUser = Depends(get_employer_user)
):
    """File this reviewer's own structured review of one attempt.

    Upserted on (attempt, reviewer), so revisiting your own scorecard edits
    it rather than adding a second one -- and so nobody else's is touched.
    That is the whole point: a decision row's id IS the attempt id, so the
    second recruiter to press a verdict used to overwrite the first in place,
    with no record that a first opinion had existed.
    """
    repo = get_repository()
    att = await repo.get(ATTEMPTS, req.attempt_id)
    if not att or att.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Attempt not found")

    if req.verdict.value not in scorecards.REVIEW_VERDICTS:
        raise HTTPException(
            status_code=400,
            detail="A review needs a verdict. Leave it unfiled rather than filing a blank one.",
        )

    assessment = await repo.get(ASSESSMENTS, att["assessment_id"])
    criteria = scorecards.criteria_for(assessment)

    review = {
        # One per reviewer per attempt. Composite rather than a fresh uuid so
        # a reviewer editing their own cannot accidentally file a second.
        "id": f"{req.attempt_id}:{user.id}",
        "attempt_id": req.attempt_id,
        "org_id": user.org_id,
        "reviewer_id": user.id,
        "reviewer_username": user.username,
        "verdict": req.verdict.value,
        "ratings": scorecards.clean_ratings(req.ratings, criteria),
        "note": (req.note or "")[: scorecards.MAX_NOTE_CHARS] or None,
        "submitted_at": iso(utc_now()),
    }
    await repo.upsert(REVIEWS, review)
    # The verdict, not the note. A note is somebody's words about a person
    # and belongs in the review row, which a deletion request can reach; the
    # log outlives it.
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="review.filed", target_type="attempt", target_id=req.attempt_id,
        detail={"verdict": req.verdict.value, "rated": len(review["ratings"])},
    )

    reviews = await repo.find(
        REVIEWS, where={"attempt_id": req.attempt_id, "org_id": user.org_id}
    )
    return {
        "review": review,
        # Filing yours is what unlocks everybody else's, so they come back
        # with the response rather than needing a second round trip.
        **scorecards.visible_to(reviews, user.id),
        "summary": scorecards.summarise(reviews, criteria),
        "criteria": criteria,
    }


@router.get("/audit")
async def read_audit(
    action: Optional[str] = None,
    target_id: Optional[str] = None,
    limit: int = 200,
    user: PublicUser = Depends(get_employer_user),
):
    """This org's audit log, newest first.

    Read only. There is no endpoint that edits or removes an entry, and there
    is deliberately none: a log somebody can edit is not a log, it is a
    document with a suggestive name.
    """
    repo = get_repository()
    entries = await repo.find(audit.COLLECTION, where={"org_id": user.org_id})

    if action:
        entries = [e for e in entries if e.get("action") == action]
    if target_id:
        entries = [e for e in entries if e.get("target_id") == target_id]

    ordered = audit.readable(entries)
    # The cap is applied AFTER sorting, so a page of 200 is the most recent
    # 200 rather than whichever 200 the repository handed back first.
    capped = ordered[: max(1, min(limit, 1000))]
    return {
        "entries": capped,
        # The unfiltered total, so a page showing 200 of 4,000 says so
        # rather than implying the log is 200 long.
        "total": len(ordered),
        "actions": sorted({str(e.get("action")) for e in ordered if e.get("action")}),
    }


# =============================================================================
# Automated Communication
# =============================================================================

@router.post("/send-invite")
async def send_invite(
    req: SendInviteRequest, user: PublicUser = Depends(get_employer_user)
):
    """Email an assessment invite + link to a candidate."""
    from config.settings import settings

    repo = get_repository()
    assessment = await repo.get(ASSESSMENTS, req.assessment_id)
    if not assessment or assessment.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Assessment not found")

    # The same path assigning a candidate takes, rather than a second copy of
    # it. This route is the manual re-send: assignment invites automatically
    # now, and this is for the candidate who says they never got it.
    from services.comms_service.mailer import send_assessment_invite

    outcome = send_assessment_invite(
        candidate_email=req.candidate_email,
        candidate_name=req.candidate_name,
        assessment_title=assessment.get("title", "Assessment"),
        base_url=settings.app_base_url,
        assignment_id=req.assignment_id,
    )
    link = outcome["link"]
    result = {"status": outcome["status"]}
    # The assessment, not the address. An email address is the single most
    # personal thing this route touches, the log outlives the rows a deletion
    # request can reach, and `data_rights.py` already set the rule: an audit
    # line must not reintroduce an identifier a deletion would remove.
    await audit.record(
        repo, org_id=user.org_id, actor_id=user.id, actor_username=user.username,
        action="invite.sent", target_type="assessment", target_id=req.assessment_id,
        detail={"delivered": str((result or {}).get("status", "unknown"))},
    )
    return {"email": result, "link": link}


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "comms"}
