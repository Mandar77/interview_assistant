"""
ATS Integration Simulator API Routes (Phase 13A).
Location: backend/services/ats_service/routes.py

A mock Greenhouse/Workday/BambooHR webhook receiver. Accepts a candidate-profile
JSON payload and auto-triggers an assessment assignment, demonstrating
ATS-readiness without a real integration.

The webhook is HMAC-signed. An earlier version accepted any request on the
grounds that provider webhooks are unauthenticated -- they are not; every real
sender signs. Since this endpoint creates assignments and sends invite email,
an unsigned version was an open relay. See signature.py.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from db import get_repository
from models.platform_schemas import (
    AssessmentAssignment,
    AssessmentStatus,
    ATSWebhookPayload,
)
from services.ats_service.signature import verify_webhook_signature

logger = logging.getLogger(__name__)

router = APIRouter()

ASSESSMENTS = "assessments"
ASSIGNMENTS = "assignments"
USERS = "users"


@router.post("/webhook", dependencies=[Depends(verify_webhook_signature)])
async def ats_webhook(payload: ATSWebhookPayload):
    """Receive a candidate from a (mock) ATS and auto-assign the assessment."""
    repo = get_repository()
    assessment = await repo.get(ASSESSMENTS, payload.assessment_id)
    if not assessment or assessment.get("org_id") != payload.org_id:
        raise HTTPException(status_code=404, detail="Assessment not found for org")
    if assessment.get("status") != AssessmentStatus.PUBLISHED.value:
        raise HTTPException(status_code=400, detail="Assessment is not published")

    username = payload.candidate_username or payload.candidate_email.split("@")[0]
    matches = await repo.find(USERS, where={"username": username})
    candidate_id = matches[0]["id"] if matches else None

    assignment = AssessmentAssignment(
        assessment_id=payload.assessment_id,
        org_id=payload.org_id,
        candidate_username=username,
        candidate_user_id=candidate_id,
    )
    await repo.insert(ASSIGNMENTS, assignment.model_dump())

    # The same invite path assigning and re-sending both use. This was a
    # third hand-rolled copy of "build a link, render the template, send" --
    # and the three had already begun to differ.
    from config.settings import settings
    from services.comms_service.mailer import send_assessment_invite

    email = send_assessment_invite(
        candidate_email=payload.candidate_email,
        candidate_name=payload.candidate_name,
        assessment_title=assessment.get("title", "Assessment"),
        base_url=settings.app_base_url,
        assignment_id=assignment.id,
    )
    assignment.invite_status = email["status"]

    logger.info(
        "ATS intake from %s: assigned %s to %s",
        payload.source,
        payload.assessment_id,
        username,
    )
    return {
        "received_from": payload.source,
        "assignment_id": assignment.id,
        "candidate_username": username,
        "invite_email": email,
    }


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "ats"}
