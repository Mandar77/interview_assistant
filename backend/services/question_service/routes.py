"""
Question Service API Routes (with SSE streaming support)
Location: backend/services/question_service/routes.py
"""

from fastapi import APIRouter, HTTPException

from utils.errors import internal_error
from utils.concurrency import LLM_GATE
from utils.observability import request_id_var
from fastapi.responses import StreamingResponse
from typing import List, Optional, AsyncGenerator
from pydantic import BaseModel, Field
import logging
import json
import asyncio

from models.schemas import (
    GeneratedQuestion,
    QuestionRequest,
    JobDescriptionInput,
    SkillTag,
    InterviewType,
    DifficultyLevel
)
from services.question_service.defence import generate_defence_questions
from services.question_service.skill_parser import parse_job_description, skill_parser
from services.question_service.generator import (
    WEAK_AREA_THRESHOLD,
    generate_questions,
    question_generator,
)

logger = logging.getLogger(__name__)

router = APIRouter()


# =============================================================================
# Request/Response Models
# =============================================================================

class SkillParseResponse(BaseModel):
    skills: List[SkillTag]
    summary: dict
    total_count: int


class QuestionGenerationResponse(BaseModel):
    questions: List[GeneratedQuestion]
    skills_used: List[str]
    total_count: int
    # True when the generator fell back to canned questions. Surfaced so the UI
    # can say so rather than presenting a stock question as a tailored one.
    used_fallback: bool = False


class AdaptiveQuestionRequest(BaseModel):
    job_description: str
    previous_scores: dict = Field(default_factory=dict)
    # Questions already asked this session, so follow-ups do not repeat them.
    asked_questions: List[str] = Field(default_factory=list)
    target_categories: Optional[List[str]] = None
    num_questions: int = Field(default=3, ge=1, le=10)


class SingleQuestionRequest(BaseModel):
    skill: str
    interview_type: InterviewType = InterviewType.TECHNICAL
    difficulty: DifficultyLevel = DifficultyLevel.MEDIUM


# =============================================================================
# SSE Streaming Helper
# =============================================================================

def format_sse(data: dict, event: str = None) -> str:
    """Format data as Server-Sent Event."""
    msg = ""
    if event:
        msg += f"event: {event}\n"
    msg += f"data: {json.dumps(data)}\n\n"
    return msg


async def generate_questions_with_progress(
    request: QuestionRequest
) -> AsyncGenerator[str, None]:
    """
    Generate questions with progress updates via SSE.
    
    Events emitted:
    - progress: Status updates during generation
    - complete: Final result with questions
    - error: If something goes wrong
    """
    try:
        # Step 1: Starting
        yield format_sse({
            "status": "starting",
            "message": "Starting question generation...",
            "progress": 0
        }, event="progress")
        
        await asyncio.sleep(0.1)  # Allow event to flush
        
        # Step 2: Parsing skills
        yield format_sse({
            "status": "parsing_skills",
            "message": "Analyzing job description...",
            "progress": 10
        }, event="progress")
        
        skills = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: parse_job_description(request.job_description, use_llm=False)
        )
        
        skill_names = request.focus_skills or [s.skill for s in skills[:10]]
        
        yield format_sse({
            "status": "skills_extracted",
            "message": f"Found {len(skills)} relevant skills",
            "skills": skill_names[:5],
            "progress": 25
        }, event="progress")
        
        await asyncio.sleep(0.1)
        
        # Step 3: LLM skill enhancement (if enabled)
        yield format_sse({
            "status": "enhancing_skills",
            "message": "Enhancing skill analysis with AI...",
            "progress": 35
        }, event="progress")
        
        # Re-parse with LLM for better skills
        skills = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: parse_job_description(request.job_description, use_llm=True)
        )
        
        skill_names = request.focus_skills or [s.skill for s in skills[:10]]
        
        yield format_sse({
            "status": "skills_ready",
            "message": f"Identified {len(skill_names)} key skills to test",
            "skills": skill_names,
            "progress": 50
        }, event="progress")
        
        await asyncio.sleep(0.1)
        
        # Step 4: Generating questions
        yield format_sse({
            "status": "generating_questions",
            "message": f"Generating {request.num_questions} {request.interview_type.value} questions...",
            "progress": 60
        }, event="progress")
        
        # This is the slow part - LLM generation
        questions = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: generate_questions(request)
        )
        
        yield format_sse({
            "status": "questions_generated",
            "message": f"Generated {len(questions)} questions",
            "progress": 90
        }, event="progress")
        
        await asyncio.sleep(0.1)
        
        # Step 5: Complete
        yield format_sse({
            "status": "complete",
            "message": "Question generation complete!",
            "progress": 100,
            "questions": [q.model_dump() for q in questions],
            "skills_used": skill_names,
            "total_count": len(questions)
        }, event="complete")
        
    except Exception as e:
        # Streamed straight to the browser, so str(e) is as exposed as any
        # HTTP response body -- it just arrives over SSE instead. Same
        # treatment as the route handlers: log the traceback, hand back the
        # request id.
        logger.error(
            "question generation stream failed: %s", type(e).__name__, exc_info=e
        )
        yield format_sse({
            "status": "error",
            "message": (
                "Question generation failed. If this keeps happening, quote "
                f"reference {request_id_var.get()} when reporting it."
            ),
            "progress": 0
        }, event="error")


# =============================================================================
# Endpoints
# =============================================================================

@router.post("/parse-skills", response_model=SkillParseResponse)
async def parse_skills(input_data: JobDescriptionInput):
    """
    Parse a job description and extract structured skill tags.
    """
    try:
        logger.info(f"Parsing job description ({len(input_data.job_description)} chars)")
        
        skills = parse_job_description(
            input_data.job_description,
            use_llm=True
        )
        
        summary = skill_parser.get_skill_summary(skills)
        
        return SkillParseResponse(
            skills=skills,
            summary=summary,
            total_count=len(skills)
        )
        
    except Exception as e:
        logger.error(f"Skill parsing failed: {e}")
        raise internal_error(e, "Skill parsing failed")


class DefenceRequest(BaseModel):
    """Ask for questions about code the candidate has just submitted."""

    code: str = Field(..., min_length=1, max_length=50_000)
    language: str = Field("python", max_length=32)
    problem_statement: Optional[str] = Field(None, max_length=10_000)
    num_questions: int = Field(3, ge=1, le=5)


class DefenceQuestion(BaseModel):
    question: str
    focus: str
    looking_for: str
    is_fallback: bool = False


class DefenceResponse(BaseModel):
    questions: List[DefenceQuestion]
    used_fallback: bool


@router.post("/defend", response_model=DefenceResponse)
def generate_defence_questions_endpoint(request: DefenceRequest):
    """Questions that probe whether the candidate understands their own code.

    The point of the exercise is that writing the solution with an AI is
    allowed -- what is being measured is whether they can account for what
    they shipped. That only works if the questions come from the submission
    itself, so they cannot be prepared for.

    The code is attacker-controlled and goes into a prompt, so it is fenced
    with a per-call nonce and every generated question is validated before it
    is returned. See services/question_service/defence.py.
    """
    try:
        with LLM_GATE:
            questions = generate_defence_questions(
                request.code,
                language=request.language,
                problem_statement=request.problem_statement,
                count=request.num_questions,
            )
        return DefenceResponse(
            questions=[DefenceQuestion(**q) for q in questions],
            used_fallback=any(q.get("is_fallback") for q in questions),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Defence question generation failed: {e}")
        raise internal_error(e, "Defence question generation failed")


@router.post("/generate", response_model=QuestionGenerationResponse)
def generate_interview_questions(request: QuestionRequest):
    """
    Generate interview questions based on job description and parameters.
    
    Note: This can take 10-60 seconds depending on hardware.
    For progress updates, use POST /generate-stream instead.
    """
    try:
        logger.info(f"Generating {request.num_questions} {request.interview_type.value} questions")
        
        # Both halves are inside the gate: the spaCy parse is the CPU-heavy
        # part and the model call is the memory-heavy one, and it is their sum
        # that the hosted box cannot run forty of at once. See
        # utils/concurrency.py for why a token bucket does not cover this.
        with LLM_GATE:
            skills = parse_job_description(request.job_description, use_llm=False)
            skills_used = request.focus_skills or [s.skill for s in skills[:10]]

            questions = generate_questions(request)
        
        return QuestionGenerationResponse(
            used_fallback=any(getattr(q, "is_fallback", False) for q in questions),
            questions=questions,
            skills_used=skills_used,
            total_count=len(questions)
        )
        
    except HTTPException:
        # Includes the gate's 503. Relabelling "busy, retry shortly" as an
        # internal error would tell the client the opposite of the truth.
        raise
    except Exception as e:
        logger.error(f"Question generation failed: {e}")
        raise internal_error(e, "Question generation failed")


@router.post("/generate-stream")
async def generate_interview_questions_stream(request: QuestionRequest):
    """
    Generate interview questions with real-time progress updates via SSE.
    
    Returns a Server-Sent Events stream with progress updates:
    
    ```
    event: progress
    data: {"status": "parsing_skills", "message": "...", "progress": 10}
    
    event: progress
    data: {"status": "generating_questions", "message": "...", "progress": 60}
    
    event: complete
    data: {"status": "complete", "questions": [...], "progress": 100}
    ```
    
    Frontend usage:
    ```javascript
    const eventSource = new EventSource('/api/v1/questions/generate-stream');
    // or with POST:
    fetch('/api/v1/questions/generate-stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(request)
    }).then(response => {
        const reader = response.body.getReader();
        // Process SSE stream...
    });
    ```
    """
    return StreamingResponse(
        generate_questions_with_progress(request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # Disable nginx buffering if proxied
        }
    )


@router.post("/generate-single", response_model=GeneratedQuestion)
def generate_single_question(request: SingleQuestionRequest):
    """Generate a single question for a specific skill."""
    try:
        with LLM_GATE:
            question = question_generator.generate_single(
                skill=request.skill,
                interview_type=request.interview_type,
                difficulty=request.difficulty
            )
        
        if not question:
            raise HTTPException(status_code=500, detail="Failed to generate question")
        
        return question
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Single question generation failed: {e}")
        raise internal_error(e, "Request")


@router.post("/generate-adaptive", response_model=QuestionGenerationResponse)
def generate_adaptive_questions(request: AdaptiveQuestionRequest):
    """Generate questions that adapt based on previous performance."""
    try:
        with LLM_GATE:
            questions = question_generator.generate_adaptive(
                job_description=request.job_description,
                previous_scores=request.previous_scores,
                target_categories=request.target_categories,
                asked_questions=request.asked_questions,
            )
        
        weak_areas = [
            cat for cat, score in request.previous_scores.items()
            if score < WEAK_AREA_THRESHOLD
        ]
        skills_used = request.target_categories or weak_areas or ["general"]
        
        return QuestionGenerationResponse(
            used_fallback=any(getattr(q, "is_fallback", False) for q in questions),
            questions=questions,
            skills_used=skills_used,
            total_count=len(questions)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Adaptive question generation failed: {e}")
        raise internal_error(e, "Request")


@router.get("/types")
async def get_interview_types():
    """Get available interview types and their descriptions."""
    return {
        "types": [
            {
                "value": "oa",
                "name": "Online Assessment",
                "description": "Coding problems with test cases",
                "typical_duration": "30-60 mins"
            },
            {
                "value": "technical",
                "name": "Technical Interview",
                "description": "Conceptual and practical questions",
                "typical_duration": "45-60 mins"
            },
            {
                "value": "system_design",
                "name": "System Design",
                "description": "Architecture and scalability problems",
                "typical_duration": "45-60 mins"
            },
            {
                "value": "behavioral",
                "name": "Behavioral",
                "description": "STAR format situational questions",
                "typical_duration": "30-45 mins"
            },
            {
                "value": "mixed",
                "name": "Mixed",
                "description": "Combination of all types",
                "typical_duration": "60-90 mins"
            }
        ],
        "difficulties": [
            {"value": "easy", "description": "Entry-level, fundamental concepts"},
            {"value": "medium", "description": "Mid-level, combined concepts"},
            {"value": "hard", "description": "Senior-level, complex problems"},
            {"value": "adaptive", "description": "Adjusts based on performance"}
        ]
    }


@router.get("/health")
def health_check():
    """Health check for the question service."""
    from utils.llm_client import get_llm_client
    
    llm_healthy = get_llm_client().check_health()
    
    return {
        "service": "question_service",
        "status": "healthy" if llm_healthy else "degraded",
        "llm_available": llm_healthy,
        "spacy_loaded": skill_parser.nlp is not None,
        "streaming_endpoint": "/api/v1/questions/generate-stream"
    }