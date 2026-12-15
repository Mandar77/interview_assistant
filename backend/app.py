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
from utils.concurrency import gate_stats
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
import time

# Two clocks, because on this host they disagree and the disagreement is the
# most useful number either of them produces.
#
# `time.time()` is wall clock: it keeps running whether or not this process
# is scheduled, so a reset in the uptime derived from it means a restart --
# which is how an out-of-memory kill looks from outside the box. That is what
# this telemetry was added for.
#
# `time.monotonic()` advances only while the container is actually running.
# Measured against the deployed free-tier instance: 1.1 seconds of monotonic
# time per 15 seconds of wall clock, sustained over two minutes with no
# restart (the in-process gate counters never reset). The platform freezes
# the container between requests, so the process is scheduled roughly 7% of
# the time.
#
# That ratio is the real capacity signal. It is also why the original failure
# looked like memory and was not: RSS sat at 239 MB of 512 throughout, while
# the instance was effectively stopped for thirteen of every fourteen
# seconds. An uptime built on monotonic alone would have reported 66 seconds
# after two minutes of life and been read as a crash loop that never
# happened.
_STARTED_WALL = time.time()
_STARTED_MONOTONIC = time.monotonic()


def _rss_mb():
    """Resident set size in MB, or None where it cannot be read.

    Straight from /proc rather than psutil: the hosted image installs
    requirements.ci.txt and deliberately carries no dependency that exists
    only to print a number. Returns None off Linux (developer laptops), which
    the caller omits from the response rather than reporting as zero.
    """
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as fh:
            resident_pages = int(fh.read().split()[1])
        return round(resident_pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 1)
    except (OSError, ValueError, IndexError, AttributeError):
        return None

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
    
    # Report on the spaCy model the skill parser already loaded at import.
    #
    # This used to call spacy.load("en_core_web_sm") itself and bind the result
    # to a local that went out of scope one line later. The model was therefore
    # loaded twice -- once by services/question_service/skill_parser.py at
    # import time, and once here to be thrown away -- so startup paid for a
    # second copy of the pipeline and got a log line for it. On a 512 MB
    # instance that spare copy is not free, and transient allocator pressure
    # during startup is exactly when an out-of-memory kill is cheapest to
    # trigger. Ask the parser what it has instead of loading anything.
    try:
        from services.question_service.skill_parser import nlp as _skill_nlp
        if _skill_nlp is not None:
            logger.info("✓ spaCy model loaded (shared with the skill parser)")
        else:
            logger.warning("✗ spaCy model not available; skill extraction is rule-based only")
    except Exception as e:
        logger.warning(f"✗ spaCy check failed: {e}")
    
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


#: How long a database probe result is reused for.
#:
#: /readyz is unauthenticated AND exempt from rate limiting, deliberately --
#: a limiter that 429s the readiness probe teaches the platform to drain a
#: healthy instance. That makes an unguarded outbound call from here a lever
#: anybody can pull: hammer /readyz, and this process hammers Supabase. The
#: cache bounds outbound probes to one per interval however many arrive.
_PROBE_TTL_SECONDS = 10.0
#: name -> (monotonic time, healthy, detail). One entry per dependency.
_probe_cache: dict[str, tuple[float, bool, str]] = {}


async def _probe_repository(repo) -> tuple[bool, str]:
    """Does the storage backend actually answer?

    Constructing a SqlRepository proves only that a URL and a key were set.
    It makes no network call, so an instance pointed at a project where
    schema.sql was never run -- or handed the anon key instead of
    service_role -- used to report "ok (SqlRepository)" here and then fail
    every single request. `healthcheck()` existed for this and nothing had
    ever called it.
    """
    probe = getattr(repo, "healthcheck", None)
    if probe is None:
        # JsonRepository writes to a local disk. If that is broken the
        # process has larger problems and will have failed before here.
        return True, f"ok ({type(repo).__name__})"

    now = time.monotonic()
    cached = _probe_cache.get("repository")
    if cached is not None and now - cached[0] < _PROBE_TTL_SECONDS:
        return cached[1], cached[2]

    healthy = await probe()
    detail = (
        f"ok ({type(repo).__name__})"
        if healthy
        else (
            f"error: {type(repo).__name__} is configured but did not answer. "
            "Check SUPABASE_URL and SUPABASE_KEY, that the key is the "
            "service_role one, and that backend/db/schema.sql has been run."
        )
    )
    _probe_cache["repository"] = (now, healthy, detail)
    return healthy, detail


async def _probe_object_store() -> tuple[bool, str]:
    """Is the configured object store reachable?

    Reported, never drained on, and the distinction is the point. A missing
    bucket or a wrong key is our own misconfiguration: it will not fix itself,
    so failing readiness on it would take every instance out of rotation and
    turn "cannot store a recording" into "cannot interview at all". The LLM is
    left unprobed for the mirror-image reason. What readiness owes the operator
    here is a clear answer in `checks`, not a 503.
    """
    now = time.monotonic()
    cached = _probe_cache.get("object_store")
    if cached is not None and now - cached[0] < _PROBE_TTL_SECONDS:
        return cached[1], cached[2]

    try:
        from db.object_store import build_from_settings

        store = build_from_settings()
        healthy = await store.healthcheck()
        name = type(store).__name__
        detail = (
            f"ok ({name})"
            if healthy
            else (
                f"error: {name} is configured but did not answer. Check that "
                f"the bucket {settings.object_store_bucket!r} exists and that "
                "SUPABASE_KEY is the service_role key. Not draining: storage "
                "being down does not stop an interview."
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("object store probe failed")
        healthy = False
        detail = (
            f"error: {type(exc).__name__}: {redact(str(exc))}"
            if isinstance(exc, _SAFE_TO_SURFACE)
            else f"error: {type(exc).__name__} (details in the server log)"
        )

    _probe_cache["object_store"] = (now, healthy, detail)
    return healthy, detail


@app.get("/readyz")
async def readiness(response: Response):
    """Should this instance receive traffic?

    Unlike liveness, this does check what the process needs in order to serve a
    request. A 503 here takes the instance out of rotation without killing it,
    which is the correct response to a dependency being briefly unavailable.
    """
    checks = {}
    ok = True

    try:
        repo = get_repository()
        healthy, detail = await _probe_repository(repo)
        checks["repository"] = detail
        ok = healthy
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
    # Reported but not fatal -- see _probe_object_store.
    _, checks["object_store"] = await _probe_object_store()

    checks["llm_provider"] = f"{settings.llm_provider} (not probed by design)"

    if not ok:
        response.status_code = 503
    return {"status": "ready" if ok else "not_ready", "checks": checks}


@app.get("/health")
def health_check():
    """Back-compat alias for /readyz, plus the capacity signals.

    Render's health check, the Docker HEALTHCHECK and the deployed frontend all
    point here, so the original keys are unchanged and nothing that reads them
    breaks. The additions exist because of a failure this endpoint actively
    hid: question generation was failing intermittently in production -- a 503
    served instantly, a 502 after 21 s -- while this route answered 200 in
    0.2 s throughout. Every signal said healthy while the product's main
    action was failing about two times in five.

    What the new fields are for:

    * `uptime_seconds` -- wall clock since start. An unexpected reset is a
      restart, which is how an out-of-memory kill looks from outside.
    * `scheduled_seconds` and `scheduled_ratio` -- how much of that uptime
      the container was actually running. On the free tier this sits near
      0.07: the platform freezes the container between requests, so the
      process is stopped for roughly thirteen of every fourteen seconds. A
      ratio this low is the capacity ceiling, and it is visible nowhere else.
    * `rss_mb` -- the hosted tier has 512 MB. Measured at 239 MB under load,
      which is what ruled memory out as the cause of the original failures.
    * `gates` -- how often work was refused for want of capacity. `rejected`
      climbing means the box needs more room, not that the code is broken.

    None of this is authentication-sensitive: it is coarse operational
    telemetry about our own process, with no user data and no configuration
    values in it.
    """
    wall = max(0.001, time.time() - _STARTED_WALL)
    scheduled = time.monotonic() - _STARTED_MONOTONIC

    body = {
        "status": "healthy",
        "service": "interview-assistant",
        "version": "0.2.0",
        "uptime_seconds": round(wall, 1),
        "features": {
            "websocket_streaming": True,
            "batch_processing": True,
            "session_persistence": True
        },
        "capacity": {
            "scheduled_seconds": round(scheduled, 1),
            # Capped at 1.0: a clock adjustment can briefly make the ratio
            # exceed one, and a number above 100% would read as a bug rather
            # than as the measurement artefact it is.
            "scheduled_ratio": round(min(1.0, scheduled / wall), 3),
            "gates": gate_stats(),
        },
    }

    rss = _rss_mb()
    if rss is not None:
        body["capacity"]["rss_mb"] = rss
    return body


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

    # Practice coding questions no longer need a server sandbox.
    #
    # They used to be hidden outright here, because Judge0 needs privileged
    # Docker and no free no-card host allows it. The frontend now runs Python
    # in the browser (Pyodide, CPython compiled to WebAssembly) on the
    # candidate's own machine, which costs this tier nothing.
    #
    # That is sufficient for practice and insufficient for assessment, and the
    # two flags below say exactly which is which. A candidate with devtools can
    # make the browser runner claim anything, so an employer's score must still
    # come from the server -- `code_execution` stays false here and the
    # assessment builder keeps refusing auto-scored coding questions. What
    # changes is that someone practising alone can now attempt one.
    return {
        "deployment_tier": "owned" if settings.llm_provider == "ollama" else "fast",
        "providers": {
            "llm": settings.llm_provider,
            "stt": settings.stt_provider,
            "exec": settings.exec_provider if exec_enabled else "browser",
        },
        "features": {
            # Server-side, trustworthy, usable for grading.
            "code_execution": exec_enabled,
            # Client-side, untrusted, practice only. The frontend still checks
            # that the browser actually supports it before relying on this.
            "browser_code_execution": True,
            # Practice coding questions are offered either way now.
            "oa_questions": True,
            "websocket_streaming": True,
            # Read the real setting. This said True unconditionally while
            # ENABLE_BODY_LANGUAGE was read by nothing, so an operator who
            # switched camera analysis off was still told it was running --
            # and it was.
            "body_language": settings.enable_body_language,
        },
        "notices": (
            {}
            if exec_enabled
            else {
                "code_execution": CODE_EXECUTION_DISABLED_MESSAGE,
                "browser_code_execution": (
                    "Coding questions run Python in your browser. Results are for your own "
                    "practice and are not verified by the server."
                ),
            }
        ),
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

# Recorded spoken answers. `video_answer` has always been a real question
# type -- the bank produces them and the scorer scores them -- but nothing
# ever populated AnswerSubmission.file_ref and AttemptRunner had no branch
# for it, so the candidate got a textarea saying "Type your answer...".
from services.recording_service.routes import router as recording_router
app.include_router(recording_router, prefix="/api/v1/recordings", tags=["Recordings"])

# A candidate's own practice history. It used to live only in their browser,
# which meant clearing site data or picking up a different laptop silently
# erased all of it -- and made signing in worth almost nothing to a
# candidate, since an account bought them a history that behaved exactly
# like not having one.
from services.practice_service.routes import router as practice_router
app.include_router(practice_router, prefix="/api/v1/practice", tags=["Practice"])

# In-IDE assistant (beta). Three modes, enforced in code rather than by
# asking the model nicely, with every turn recorded so a reviewer can see
# what help was taken. Pairs with the grounded defence grader: permitting an
# agent and then asking the candidate to account for what it wrote is a
# measurement, where usage visibility alone is only an observation.
from services.assist_service.routes import router as assist_router
app.include_router(assist_router, prefix="/api/v1/assist", tags=["Assistant"])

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