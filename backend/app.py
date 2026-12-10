"""
Interview Assistant - Main FastAPI Application
Author: Mandar
Description: Entry point for the Interview Assistant backend API
Location: backend/app.py

Includes WebSocket support for real-time speech streaming.
"""

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from db import get_repository

# Exceptions whose message this service authored and may therefore show to an
# unauthenticated caller on /readyz. Everything else is reported by type only.
_SAFE_TO_SURFACE = (RuntimeError,)
from utils.rate_limit import RateLimitMiddleware
from utils.error_tracking import init_error_tracking
from utils.observability import (
    RequestContextMiddleware,
    configure_logging,
    redact,
)
from contextlib import asynccontextmanager
import logging
import sys
import os

# Add paths for imports
sys.path.insert(0, ".")
sys.path.insert(0, "..")

from config.settings import settings

# Structured logging. JSON in production so a log backend can index the
# fields; the readable format locally, because JSON lines are for searching,
# not for watching a terminal. See utils/observability.py -- it also redacts
# tokens and keys, which reach logs by accident more often than by design.
configure_logging(debug=settings.debug, json_logs=not settings.debug)
logger = logging.getLogger(__name__)

# Before the routers import, so a failure during startup is reported rather
# than only appearing in a log nobody is watching yet. No-op without a DSN.
init_error_tracking(
    dsn=settings.sentry_dsn,
    environment=settings.app_env,
    release=os.environ.get("RENDER_GIT_COMMIT"),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events."""
    # Startup
    logger.info("=" * 50)
    logger.info("Starting Interview Assistant API...")
    logger.info(f"Environment: {settings.app_env}")
    logger.info(f"Debug mode: {settings.debug}")
    logger.info(f"Ollama URL: {settings.ollama_base_url}")
    logger.info(f"Ollama Model: {settings.ollama_model}")
    
    # Ensure data directory exists for session storage
    os.makedirs("data/sessions", exist_ok=True)
    logger.info("✓ Session storage directory ready")
    
    # Check Ollama connection
    try:
        from utils.llm_client import get_llm_client
        llm = get_llm_client()
        if llm.check_health():
            logger.info("✓ Ollama connection successful")
        else:
            logger.warning("✗ Ollama not available - some features will be limited")
    except Exception as e:
        logger.warning(f"✗ Ollama check failed: {e}")
    
    # Check spaCy
    try:
        import spacy
        nlp = spacy.load("en_core_web_sm")
        logger.info("✓ spaCy model loaded")
    except Exception as e:
        logger.warning(f"✗ spaCy model not available: {e}")
    
    # Check Whisper
    try:
        from services.speech_service.transcriber import transcriber
        health = transcriber.check_health()
        if health["status"] == "healthy":
            logger.info(f"✓ Whisper model loaded ({settings.whisper_model_size})")
        else:
            logger.warning(f"✗ Whisper not ready: {health}")
    except Exception as e:
        logger.warning(f"✗ Whisper check failed: {e}")
    
    logger.info("=" * 50)
    logger.info("WebSocket endpoint available at: /api/v1/speech/stream")
    logger.info("=" * 50)
    
    yield
    
    # Shutdown
    logger.info("Shutting down Interview Assistant API...")


# Initialize FastAPI app
app = FastAPI(
    title="Interview Assistant API",
    description="Multi-modal AI interview coaching and evaluation platform with real-time streaming support",
    version="0.2.0",
    lifespan=lifespan
)

def _allowed_origins() -> list[str]:
    """
    Browser origins permitted to call this API.

    Local dev ports are always allowed. Deployed origins come from config,
    because on the hosted tier the frontend lives on a different domain to the
    backend (Cloudflare Pages -> Render) and would otherwise be blocked by CORS.

    A "*" wildcard is not an option: allow_credentials=True makes browsers
    reject it, so the list has to be explicit.
    """
    from config.settings import settings as _s

    origins = [
        "http://localhost:3000",      # React default
        "http://localhost:5173",      # Vite default
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "http://localhost:8080",      # Alternative dev port
    ]

    # Where the frontend is served from (also used for invite links).
    base = (_s.app_base_url or "").strip().rstrip("/")
    if base and base not in origins:
        origins.append(base)

    # Any additional deployed frontends.
    for extra in (_s.cors_allowed_origins or "").split(","):
        extra = extra.strip().rstrip("/")
        if extra and extra not in origins:
            origins.append(extra)

    return origins


ALLOWED_ORIGINS = _allowed_origins()
logger.info("CORS allowed origins: %s", ALLOWED_ORIGINS)

# CORS middleware for frontend communication
# Note: WebSocket connections need explicit origin handling
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Rate limiting. Registered AFTER CORS so that it runs INSIDE it: Starlette
# applies middleware in reverse order of registration, so a 429 produced here
# still passes back out through CORSMiddleware and arrives with the right
# Access-Control-Allow-Origin header. Registered the other way round, a browser
# would report a CORS failure instead of the 429 and the limit would look like
# a bug. See utils/rate_limit.py for the per-path rules.
app.add_middleware(RateLimitMiddleware)

# Registered last, so it runs first: Starlette applies middleware in reverse
# order of registration. Everything downstream -- the rate limiter included --
# then logs under a request id, and every response carries X-Request-ID for a
# user to quote in a bug report.
app.add_middleware(RequestContextMiddleware)


# =============================================================================
# Health & Info Endpoints
# =============================================================================

@app.get("/livez")
def liveness():
    """Is the process alive?

    Deliberately checks NOTHING. A liveness probe answers one question: should
    this process be killed and restarted? Checking a dependency here is a
    classic self-inflicted outage -- the database hiccups, every instance fails
    liveness, the platform restarts all of them, and now you have an outage
    plus a thundering herd of cold starts against a database that was only
    briefly slow. Dependency health belongs in readiness, below.
    """
    return {"status": "alive"}


@app.get("/readyz")
def readiness(response: Response):
    """Should this instance receive traffic?

    Unlike liveness, this does check what the process needs in order to serve a
    request. A 503 here takes the instance out of rotation without killing it,
    which is the correct response to a dependency being briefly unavailable.
    """
    checks = {}
    ok = True

    try:
        repo = get_repository()
        checks["repository"] = f"ok ({type(repo).__name__})"
    except Exception as exc:  # noqa: BLE001
        # The exception TYPE alone is not actionable -- "RuntimeError" could be
        # unset credentials, a missing table or a rejected key, and the
        # operator reading this has no logs in front of them. So the message is
        # surfaced, but only for the exceptions raised deliberately on this
        # path, whose text was written to name the wrong setting and never echo
        # a value or a response body.
        #
        # Anything else gets its type and nothing more. An unexpected exception
        # carries whatever the library that raised it chose to put in the
        # string -- a filesystem path, a connection URL, a driver version --
        # and /readyz is reachable by anyone. CodeQL flagged exactly this
        # (py/stack-trace-exposure) and was right: the earlier version trusted
        # every exception to be one of mine.
        #
        # The full text is always logged, so nothing is lost for whoever has
        # the logs.
        logger.exception("readiness check failed")
        if isinstance(exc, _SAFE_TO_SURFACE):
            checks["repository"] = f"error: {type(exc).__name__}: {redact(str(exc))}"
        else:
            checks["repository"] = (
                f"error: {type(exc).__name__} (details in the server log)"
            )
        ok = False

    # The LLM provider is NOT checked. It is a third party on a free tier, and
    # the app degrades rather than fails when it is unavailable -- question
    # generation falls back. Draining an instance because someone else is
    # rate-limiting us would turn their problem into our outage.
    checks["llm_provider"] = f"{settings.llm_provider} (not probed by design)"

    if not ok:
        response.status_code = 503
    return {"status": "ready" if ok else "not_ready", "checks": checks}


@app.get("/health")
def health_check():
    """Back-compat alias for /readyz.

    Render's health check, the Docker HEALTHCHECK and the deployed frontend all
    point here, so it keeps working and keeps its original response shape. New
    probes should use /livez or /readyz, which answer different questions.
    """
    return {
        "status": "healthy",
        "service": "interview-assistant",
        "version": "0.2.0",
        "features": {
            "websocket_streaming": True,
            "batch_processing": True,
            "session_persistence": True
        }
    }


@app.get("/api/v1/config")
async def runtime_config():
    """
    Which providers and features this deployment actually has.

    The frontend reads this at boot so it can hide capabilities the backend
    cannot serve. The hosted tier runs without code execution (Judge0 needs
    privileged Docker), and offering a coding question that cannot be submitted
    is worse than not offering it.
    """
    from config.settings import settings
    from services.code_execution_service.executor import (
        CODE_EXECUTION_DISABLED_MESSAGE,
        code_execution_enabled,
    )

    exec_enabled = code_execution_enabled()

    return {
        "deployment_tier": "owned" if settings.llm_provider == "ollama" else "fast",
        "providers": {
            "llm": settings.llm_provider,
            "stt": settings.stt_provider,
            "exec": settings.exec_provider,
        },
        "features": {
            "code_execution": exec_enabled,
            # OA questions are only useful when their submissions can be run.
            "oa_questions": exec_enabled,
            "websocket_streaming": True,
            "body_language": True,
        },
        "notices": {} if exec_enabled else {"code_execution": CODE_EXECUTION_DISABLED_MESSAGE},
    }


@app.get("/")
async def root():
    """Root endpoint with API info."""
    return {
        "message": "Interview Assistant API",
        "version": "0.2.0",
        "docs": "/docs",
        "health": "/health",
        "endpoints": {
            "questions": "/api/v1/questions",
            "speech": "/api/v1/speech",
            "speech_stream": "ws://localhost:8000/api/v1/speech/stream?session_id=<uuid>",
            "evaluation": "/api/v1/evaluation",
            "feedback": "/api/v1/feedback",
            "auth": "/api/v1/auth",
            "assessments": "/api/v1/assessments",
            "workspace": "/api/v1/workspace",
            "culture": "/api/v1/culture",
            "recruiter": "/api/v1/recruiter",
            "ats": "/api/v1/ats",
            "scheduler": "/api/v1/scheduler"
        },
        "websocket_info": {
            "endpoint": "/api/v1/speech/stream",
            "protocol": "Send binary audio chunks, receive JSON transcripts",
            "query_params": "session_id (required)"
        }
    }


# =============================================================================
# Route Imports
# =============================================================================

# Question Service (Phase 2)
from services.question_service.routes import router as question_router
app.include_router(question_router, prefix="/api/v1/questions", tags=["Questions"])

# Speech Service (Phase 4) - includes WebSocket endpoint
from services.speech_service.routes import router as speech_router
app.include_router(speech_router, prefix="/api/v1/speech", tags=["Speech"])

# Evaluation Service (Phase 7)
from services.evaluation_service.routes import router as evaluation_router
app.include_router(evaluation_router, prefix="/api/v1/evaluation", tags=["Evaluation"])

# Code Execution Service (Phase 6)
from services.code_execution_service.routes import router as code_execution_router
app.include_router(code_execution_router, prefix="/api/v1/code-execution", tags=["Code Execution"])

# Vision Service (Phase 6)
from services.vision_service.routes import router as vision_router
app.include_router(vision_router, prefix="/api/v1/vision", tags=["Vision"])

# Feedback Service (Phase 7)
from services.feedback_service.routes import router as feedback_router
app.include_router(feedback_router, prefix="/api/v1/feedback", tags=["Feedback"])

# =============================================================================
# Platform Services (Phase 9+) - two-sided hiring platform
# =============================================================================

# Auth & Tenancy (Phase 9)
from services.auth_service.routes import router as auth_router
from services.auth_service.data_rights import router as data_rights_router
app.include_router(auth_router, prefix="/api/v1/auth", tags=["Auth"])
# Export and deletion live under the same prefix so they sit beside /me.
app.include_router(data_rights_router, prefix="/api/v1/auth", tags=["Auth"])

# Employer "Assessment Studio" (Phase 10)
from services.assessment_service.routes import router as assessment_router
app.include_router(assessment_router, prefix="/api/v1/assessments", tags=["Assessments"])

# Candidate "Interview Workspace" + proctoring (Phase 11)
from services.proctoring_service.routes import router as proctoring_router
app.include_router(proctoring_router, prefix="/api/v1/workspace", tags=["Workspace"])

# Org Culture Crawler (Phase 12)
from services.culture_service.routes import router as culture_router
app.include_router(culture_router, prefix="/api/v1/culture", tags=["Culture"])

# Recruiter Decision Panel + Comms (Phase 13C/D)
from services.comms_service.routes import router as comms_router
app.include_router(comms_router, prefix="/api/v1/recruiter", tags=["Recruiter"])

# ATS Integration Simulator (Phase 13A)
from services.ats_service.routes import router as ats_router
app.include_router(ats_router, prefix="/api/v1/ats", tags=["ATS"])

# Live Interview Scheduler (Phase 13F)
from services.scheduler_service.routes import router as scheduler_router
app.include_router(scheduler_router, prefix="/api/v1/scheduler", tags=["Scheduler"])

# =============================================================================
# Error Handlers
# =============================================================================

@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    logger.error(f"Unhandled exception: {exc}")
    return {
        "error": "Internal server error",
        "detail": str(exc) if settings.debug else "An error occurred"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.debug,
        # Don't reload on runtime data writes (sessions, platform JSON store).
        reload_excludes=["data/*", "data/**/*", "*.json"],
        ws_ping_interval=30,  # WebSocket keep-alive
        ws_ping_timeout=30
    )