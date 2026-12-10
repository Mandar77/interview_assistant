"""
Auth Service API Routes - signup, login, current user (Phase 9).
Location: backend/services/auth_service/routes.py
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
import re

from fastapi import APIRouter, Depends, HTTPException

from utils.errors import internal_error

from db import get_repository
from models.platform_schemas import (
    LoginRequest,
    Organization,
    PublicUser,
    SignupRequest,
    TokenResponse,
    User,
    UserRole,
)
from services.auth_service.dependencies import get_current_user
from services.auth_service.password_policy import (
    PasswordRejected,
    validate_password,
)
from services.auth_service.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)

logger = logging.getLogger(__name__)

router = APIRouter()

USERS = "users"
ORGS = "organizations"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "org"


def _public(user_doc: dict) -> PublicUser:
    return PublicUser(
        id=user_doc["id"],
        email=user_doc["email"],
        username=user_doc["username"],
        full_name=user_doc.get("full_name"),
        role=user_doc["role"],
        org_id=user_doc.get("org_id"),
    )


@router.post("/signup", response_model=TokenResponse)
async def signup(req: SignupRequest):
    """Register a candidate or employer admin. Employer admins create an org."""
    repo = get_repository()

    # Full policy before any write: length, bcrypt's byte ceiling, and the
    # breach corpus. Pydantic has already applied the cheap length bounds; this
    # adds the checks that need code or a network call.
    try:
        await validate_password(req.password)
    except PasswordRejected as exc:
        raise internal_error(exc, "Request", 422)

    # Uniqueness checks (email + username).
    if await repo.find(USERS, where={"email": req.email}):
        raise HTTPException(status_code=409, detail="Email already registered")
    if await repo.find(USERS, where={"username": req.username}):
        raise HTTPException(status_code=409, detail="Username already taken")

    org_id = None
    if req.role == UserRole.EMPLOYER_ADMIN:
        if not req.organization_name:
            raise HTTPException(
                status_code=400,
                detail="organization_name is required for employer signup",
            )
        org = Organization(
            name=req.organization_name,
            slug=_slugify(req.organization_name),
        )
        await repo.insert(ORGS, org.model_dump())
        org_id = org.id

    user = User(
        email=req.email,
        username=req.username,
        full_name=req.full_name,
        role=req.role,
        org_id=org_id,
        password_hash=hash_password(req.password),
    )
    doc = await repo.insert(USERS, user.model_dump())

    if org_id:
        await repo.update(ORGS, org_id, {"created_by": user.id})

    token = create_access_token(user.id, user.role.value, org_id)
    return TokenResponse(access_token=token, user=_public(doc))


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest):
    """Authenticate by email or username + password."""
    repo = get_repository()

    matches = await repo.find(USERS, where={"email": req.email_or_username})
    if not matches:
        matches = await repo.find(USERS, where={"username": req.email_or_username})
    if not matches:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    user_doc = matches[0]
    stored_hash = user_doc.get("password_hash", "")
    if not verify_password(req.password, stored_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Transparent upgrade to Argon2id. Login is the only moment the plaintext
    # exists, so it is the only moment a stored hash can be re-derived -- the
    # alternative is forcing every existing user through a password reset for
    # an improvement they did not ask for and cannot see.
    #
    # Deliberately best-effort: a failure to persist the upgraded hash must not
    # fail a login that already succeeded. The old hash stays valid and the
    # next login tries again.
    if needs_rehash(stored_hash):
        try:
            await repo.update(
                USERS, user_doc["id"], {"password_hash": hash_password(req.password)}
            )
            logger.info("password hash upgraded", extra={"user_id": user_doc["id"]})
        except Exception as exc:  # noqa: BLE001
            logger.warning("password hash upgrade failed: %s", type(exc).__name__)

    token = create_access_token(
        user_doc["id"], user_doc["role"], user_doc.get("org_id")
    )
    return TokenResponse(access_token=token, user=_public(user_doc))


@router.post("/logout")
async def logout(user: PublicUser = Depends(get_current_user)):
    """Invalidate every token issued to the caller before now.

    There was no server-side logout at all: the browser dropped the token and
    the token remained valid for the rest of its hour.

    This stamps the user record rather than denylisting a token id, so it costs
    no extra lookup on subsequent requests -- the record is already loaded to
    authenticate them. It also means "sign out everywhere", which is the right
    default, because the reason to revoke is usually that a token may be
    somewhere it should not be and you rarely know which one.
    """
    now = int(datetime.now(timezone.utc).timestamp())
    await get_repository().update(USERS, user.id, {"tokens_valid_after": now})
    logger.info("tokens revoked", extra={"user_id": user.id})
    return {"status": "logged_out", "tokens_invalid_before": now}


@router.get("/me", response_model=PublicUser)
async def me(user: PublicUser = Depends(get_current_user)):
    """Return the currently authenticated user."""
    return user


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "auth"}
