# backend/config/settings.py

"""
Application Settings - Environment Configuration
Uses pydantic-settings for type-safe configuration management
"""

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices, Field
from typing import Optional
from functools import lru_cache


DEV_JWT_SECRET = "dev-insecure-secret-change-in-production"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Application
    app_env: str = "development"
    debug: bool = True
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    
    # Database
    #
    # There is no direct postgres connection anywhere in this codebase. The SQL
    # backend talks to Supabase over PostgREST (db/sql_repository.py), so the two
    # fields below are the entire connection story. A localhost DSN sat here for
    # a long time under a name that implied otherwise, and nothing ever read it.
    supabase_url: Optional[str] = None
    supabase_key: Optional[str] = None
    
    # Ollama (Local LLM)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_embedding_model: str = "nomic-embed-text"
    # Ollama defaults to a small context (2048 for most models) unless asked.
    # Grounded prompts plus a full OA question with test cases and starter code
    # in three languages get close to that ceiling, and anything past it is
    # silently dropped mid-JSON.
    ollama_num_ctx: int = 8192
    
    # Whisper (Speech-to-Text)
    whisper_model_size: str = "base"  # tiny, base, small, medium, large
    whisper_device: str = "cpu"  # cpu or cuda
    
    # Object storage (db/object_store.py).
    #
    # Four AWS settings used to sit here -- region, key, secret, bucket name --
    # read by nothing, for an account that is closed, which made the tree look
    # half-wired for S3 when there was no storage layer at all. These three are
    # read by build_from_settings(), and tests/test_settings_reachability.py
    # fails if that stops being true.
    #
    # Supabase rather than R2: the no-card constraint. Cloudflare's docs never
    # say whether R2's free tier needs a card, but enabling it is a documented
    # checkout flow and their billing docs say a payment method is required to
    # purchase products. Supabase Storage is the same project and key as the
    # database above, so it needs no new account and no checkout at all.
    object_store_backend: str = Field(
        default="local", description="Object storage: local | supabase"
    )
    object_store_bucket: str = Field(
        default="interview-artifacts",
        description="Supabase Storage bucket; must already exist",
    )
    object_store_dir: str = Field(
        default="data/objects", description="Where OBJECT_STORE_BACKEND=local writes"
    )

    # ✅ NEW: Judge0 Configuration
    judge0_api_key: str = Field(default="", description="Judge0 RapidAPI key for hosted service")
    judge0_use_hosted: bool = Field(default=True, description="Use hosted Judge0 API vs local Docker")
    judge0_base_url: str = Field(default="http://localhost:2358", description="Base URL for local Judge0 instance")

    # ✅ NEW: Hugging Face Configuration
    hf_token: str = Field(default="", description="Hugging Face API token for Vision-LLM", env="HF_TOKEN")
        
    # Feature Flags
    #
    # Each flag below is read where the capability it governs is used, and
    # tests/test_settings_reachability.py fails if that stops being true. Both
    # were read nowhere at all: setting ENABLE_BODY_LANGUAGE=false left the
    # camera analysis running, still sampling the candidate and still feeding
    # their score. A switch that reports success and changes nothing is worse
    # than no switch, because someone relies on it.
    #
    # Code execution is deliberately not a flag here. `exec_provider` is its real
    # gate (code_execution_service/executor.py); a second switch sat beside it
    # defaulting to True and read by nothing, which is how the wrong one gets
    # reached for.
    enable_hallucination_check: bool = True
    enable_body_language: bool = True

    # ✅ Platform (Phase 9+) - auth & multi-tenancy
    storage_backend: str = Field(default="json", description="Platform storage: json | sql")
    # The deployment has always set JWT_SECRET_KEY, but this field reads
    # JWT_SECRET, and model_config sets extra="ignore" -- so the mismatch was
    # swallowed and production signed every token with the default below, which
    # is a literal in a public repository. Accept both names so neither spelling
    # can silently fall through again.
    jwt_secret: str = Field(
        default=DEV_JWT_SECRET,
        validation_alias=AliasChoices("JWT_SECRET", "JWT_SECRET_KEY"),
        description="HMAC secret for signing JWTs. MUST be overridden in production.",
    )
    jwt_algorithm: str = "HS256"
    # Shared secret for the ATS webhook HMAC. Unset is tolerated outside
    # production and fatal inside it -- see services/ats_service/signature.py.
    # Outbound: telling the ATS what was decided. Empty URL means off, which
    # is the default -- an integration that posts candidate data somewhere
    # should be something an operator switched on deliberately.
    #
    # Operator config rather than a per-org field on purpose: a URL any
    # employer admin could set is an SSRF primitive pointed at this service's
    # own network. Read by services/ats_service/outbound.py.
    ats_outbound_url: str = Field(
        default="", description="Where to POST hiring decisions; empty disables it"
    )
    # Separate from the inbound secret deliberately. One key in both
    # directions means a compromised receiver can forge requests back INTO
    # this service.
    ats_outbound_secret: str = Field(
        default="", description="HMAC key for outbound webhooks"
    )

    ats_webhook_secret: str = Field(
        default="",
        validation_alias=AliasChoices("ATS_WEBHOOK_SECRET",),
        description="HMAC secret the ATS sender shares with this receiver.",
    )
    # Shared secret for the maintenance sweeps under /internal/cron.
    #
    # Unset disables those endpoints entirely rather than leaving them open.
    # They mutate candidate records and trigger scoring, so the failure mode
    # of the alternative is "anyone on the internet can close every live
    # attempt". Fail closed.
    cron_secret: str = Field(
        default="",
        validation_alias=AliasChoices("CRON_SECRET",),
        description="Shared secret the external cron presents to /internal/cron/*.",
    )
    # How long each class of record is kept, in days. UNSET MEANS FOR EVER.
    #
    # There is deliberately no default. A default would decide somebody's
    # retention policy for them, and they would find out by losing an
    # employer's hiring record -- which is a far worse outcome than keeping
    # data longer than strictly needed. A deployment that sets none of these
    # behaves exactly as it did before retention existed.
    #
    # Only relevant since Supabase was switched on: before that, Render's
    # disk was ephemeral and the platform forgot everything on each redeploy.
    retention_attempts_days: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("RETENTION_ATTEMPTS_DAYS",),
        description="Days to keep a DECIDED attempt and its events after submission.",
    )
    retention_audit_days: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("RETENTION_AUDIT_DAYS",),
        description="Days to keep audit log entries.",
    )
    retention_invites_days: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("RETENTION_INVITES_DAYS",),
        description="Days to keep organisation invites, spent or otherwise.",
    )
    # An attempt nobody has decided on is still somebody's open work, so it
    # outlives the ordinary window. Has a default because it only ever makes
    # retention SAFER: with no attempts window set, nothing is deleted
    # regardless of what this says.
    retention_undecided_grace_days: int = Field(
        default=180,
        validation_alias=AliasChoices("RETENTION_UNDECIDED_GRACE_DAYS",),
        description="Minimum days an undecided attempt is kept, whatever the window.",
    )

    # Optional error tracking. Unset means Sentry is never imported and
    # nothing is sent -- see utils/error_tracking.py.
    sentry_dsn: str = Field(
        default="",
        validation_alias=AliasChoices("SENTRY_DSN",),
        description="Sentry DSN. Empty disables error tracking entirely.",
    )
    # Was 7 days. A stolen token stayed valid for a week and there is no
    # revocation list, so the window was the whole exposure.
    jwt_expire_minutes: int = Field(
        default=60,
        validation_alias=AliasChoices("JWT_EXPIRE_MINUTES",),
        description="Access-token lifetime in minutes.",
    )

    # ✅ Platform - email (Phase 13D). If unset, emails are logged not sent.
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_from: Optional[str] = None

    # ─────────────────────────────────────────────────────────────────────
    # Phase 14 — pluggable providers
    #
    # The same commit deploys two ways:
    #   "fast"  hosted, $0, no card: gemini + groq + render + supabase
    #   "owned" self-hosted on your own box: ollama + local whisper + judge0
    # Nothing below changes application code — only which adapter is loaded.
    # ─────────────────────────────────────────────────────────────────────

    # gemini | ollama | fake   ("fake" is deterministic; used by CI)
    llm_provider: str = "ollama"
    # groq | whisper_local
    stt_provider: str = "whisper_local"
    # judge0 | disabled   (hosted tier runs "disabled" until a Piston key lands)
    exec_provider: str = "judge0"

    # Google AI Studio — free tier, no credit card, 1M context.
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-flash-latest"
    # Tried when the primary returns persistent 503 "high demand". The free
    # endpoints are shared, so capacity failures are common under load.
    gemini_fallback_model: str = "gemini-3-flash-preview"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    # Groq — free Whisper STT (and optional chat), no credit card.
    groq_api_key: Optional[str] = None
    groq_stt_model: str = "whisper-large-v3-turbo"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # Extra browser origins allowed to call this API, comma-separated.
    # The frontend is deployed to a different domain than the backend on the
    # hosted tier (Cloudflare Pages -> Render), and allow_credentials=True means
    # a "*" wildcard is rejected by browsers — so the list must be explicit.
    # e.g. "https://interview-assistant.pages.dev,https://box.tailnet.ts.net"
    cors_allowed_origins: str = ""

    # Shared request budget for hosted providers.
    llm_request_timeout_seconds: int = 120
    # Free tiers rate-limit per minute and an interview arrives as a burst
    # (generate, then grade each answer), so client-side backoff is required
    # or the engine reports "not assessed" mid-demo.
    llm_max_retries: int = 3
    llm_retry_base_seconds: float = 2.0
    # Hard wall-clock budget for one logical completion, including every
    # retry and the fallback model. Retry COUNTS alone are the wrong
    # control: 3 retries x exponential backoff, doubled by the fallback
    # path, reached ~148s worst case — past most platform request
    # timeouts, and far past what a user will wait for one graded answer.
    # On expiry the engine reports "not assessed", which is honest and
    # already handled downstream.
    llm_deadline_seconds: float = 45.0

    # ✅ Platform - candidate workspace base URL (for invite/assessment links)
    app_base_url: str = "http://localhost:5173"
    
    # ✅ UPDATED: Use SettingsConfigDict for Pydantic v2
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"  # ✅ CRITICAL: Allows extra env vars without validation errors
    )


def _assert_production_safe(s: "Settings") -> None:
    """Refuse to boot a production process with development defaults.

    The JWT secret misconfiguration was invisible precisely because it degraded
    silently. Anything that would be a security hole in production should stop
    the process here instead of serving traffic with a published key.
    """
    if s.app_env.lower() not in ("production", "prod"):
        return

    problems = []
    if s.jwt_secret == DEV_JWT_SECRET:
        problems.append(
            "JWT_SECRET is still the development default, which is published in "
            "the public repository. Anyone can forge a token for any user or role."
        )
    if len(s.jwt_secret) < 32:
        problems.append("JWT_SECRET is shorter than 32 characters.")
    if s.debug:
        problems.append("DEBUG is true in production.")

    if problems:
        bullets = "".join("\n  - " + p for p in problems)
        raise RuntimeError("Refusing to start in production:" + bullets)


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    s = Settings()
    _assert_production_safe(s)
    return s


# Global settings instance
settings = get_settings()