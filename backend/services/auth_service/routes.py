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
    JoinRequest,
    LoginRequest,
    OrgInviteRequest,
    Organization,
    PublicUser,
    SignupRequest,
    TokenResponse,
    User,
    UserRole,
)
from services.auth_service import org_invites
from services.auth_service.dependencies import get_current_user, get_employer_user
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
INVITES = "org_invites"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "org"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


@router.post("/join", response_model=TokenResponse)
async def join(req: JoinRequest):
    """Create an account inside the organisation that invited you.

    The order of the checks is the point. A garbage token must cost one
    indexed lookup and nothing else -- `validate_password` reaches the breach
    corpus over the network and `hash_password` is Argon2id, which is
    deliberately expensive and runs on a 0.1-CPU instance. Doing either before
    knowing the token is real would turn a loop of random tokens into a way to
    exhaust the box, which matters more here than on /signup because this
    endpoint is deliberately the loosest of the three.
    """
    repo = get_repository()

    matches = await repo.find(
        INVITES, where={"token_hash": org_invites.digest(req.invite_token)}
    )
    invite = matches[0] if matches else None
    invite_state = org_invites.state(invite)
    if invite_state != "pending":
        raise HTTPException(status_code=400, detail=org_invites.refusal(invite_state))
    # Bound to one address. A forwarded link is not an invitation.
    if not org_invites.acceptable_by(invite, req.email):
        raise HTTPException(
            status_code=400,
            detail="That invite was sent to a different email address.",
        )

    if await repo.find(USERS, where={"email": req.email}):
        raise HTTPException(status_code=409, detail="Email already registered")
    if await repo.find(USERS, where={"username": req.username}):
        raise HTTPException(status_code=409, detail="Username already taken")

    try:
        await validate_password(req.password)
    except PasswordRejected as exc:
        raise internal_error(exc, "Request", 422)

    # The invite decides both. Nothing in the request can influence either,
    # which is why neither is a field on JoinRequest.
    org_id = invite["org_id"]
    role = UserRole(invite["role"])

    user = User(
        email=req.email,
        username=req.username,
        full_name=req.full_name,
        role=role,
        org_id=org_id,
        password_hash=hash_password(req.password),
    )
    doc = await repo.insert(USERS, user.model_dump())

    # Single use, marked AFTER the account exists: a signup that fails on the
    # last step leaves the invite usable rather than burning it.
    await repo.update(INVITES, invite["id"], {
        "accepted_at": _now_iso(),
        "accepted_by": user.id,
    })
    logger.info("org invite accepted", extra={"invite_id": invite["id"]})

    token = create_access_token(user.id, role.value, org_id)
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


# =============================================================================
# Organisation membership
# =============================================================================

async def _admin(user: PublicUser) -> PublicUser:
    """Only an org admin may change who is in the org.

    `get_employer_user` lets members through, which is right for reading
    candidates and wrong for handing out memberships -- otherwise anybody you
    invite to review can invite anybody else.
    """
    if user.role != UserRole.EMPLOYER_ADMIN:
        raise HTTPException(
            status_code=403, detail="Only an organisation admin can manage members"
        )
    return user


@router.post("/org/invites")
async def create_invite(
    req: OrgInviteRequest, user: PublicUser = Depends(get_employer_user)
):
    """Invite one person into the caller's organisation.

    The plaintext token is returned HERE AND NOWHERE ELSE -- only its digest
    is stored, so the link cannot be shown again and is reissued instead.
    """
    await _admin(user)
    repo = get_repository()
    email = org_invites.normalise_email(req.email)

    if await repo.find(USERS, where={"email": email}):
        # An invite can only create a new account. Flipping an existing one
        # into an org would change somebody's privileges on the say-so of a
        # third party, and a candidate account carries submissions.
        raise HTTPException(
            status_code=409,
            detail="Someone already has an account with that email address.",
        )

    org = await repo.get(ORGS, user.org_id)
    invite, token = org_invites.build(
        org_id=user.org_id,
        org_name=(org or {}).get("name"),
        email=email,
        role=req.role,
        invited_by=user.id,
        invited_by_username=user.username,
    )
    await repo.insert(INVITES, invite)
    # Only server-generated values. `invite["id"]` comes from `secrets` and
    # the flag is a comparison, so neither can carry a forged log line --
    # utils/observability.py strips control characters centrally, but not
    # adding a 43rd call site for that to cover is cheaper than relying on it.
    # The org is not repeated here: the invite row carries it, and the
    # formatter already stamps a request id to correlate on.
    logger.info(
        "org invite created",
        extra={
            "invite_id": invite["id"],
            "admin_invite": invite["role"] == org_invites.INVITABLE_ROLES[1],
        },
    )
    return {
        "invite": {k: v for k, v in invite.items() if k != "token_hash"},
        # Shown once. See services/auth_service/org_invites.py.
        "token": token,
    }


@router.get("/org/invites")
async def list_invites(user: PublicUser = Depends(get_employer_user)):
    """Pending and past invites for the caller's organisation."""
    await _admin(user)
    repo = get_repository()
    rows = await repo.find(INVITES, where={"org_id": user.org_id})
    return {"invites": org_invites.for_admin(rows)}


@router.delete("/org/invites/{invite_id}")
async def revoke_invite(
    invite_id: str, user: PublicUser = Depends(get_employer_user)
):
    """Cancel an invite that has not been accepted."""
    await _admin(user)
    repo = get_repository()
    invite = await repo.get(INVITES, invite_id)
    if not invite or invite.get("org_id") != user.org_id:
        raise HTTPException(status_code=404, detail="Invite not found")
    if org_invites.state(invite) == "accepted":
        # The account already exists; cancelling the invite would not remove
        # it, and saying "revoked" would imply it had.
        raise HTTPException(
            status_code=409,
            detail="That invite was already accepted. Remove the member instead.",
        )
    await repo.update(INVITES, invite_id, {"revoked_at": _now_iso()})
    return {"revoked": invite_id}


@router.get("/org/invites/{token}/preview")
async def preview_invite(token: str):
    """What the holder of a link may be told, before they have an account.

    Unauthenticated by necessity -- the point is to render a signup page for
    somebody who has no account yet. It returns the org NAME, the role and the
    address the invite names, and nothing about the organisation's work.
    """
    repo = get_repository()
    matches = await repo.find(INVITES, where={"token_hash": org_invites.digest(token)})
    if not matches:
        # Same shape as an expired one: a prober must not be able to tell a
        # wrong token from a real-but-stale one.
        return {"state": "unknown", "detail": org_invites.refusal("unknown")}
    view = org_invites.preview(matches[0])
    if view["state"] != "pending":
        view["detail"] = org_invites.refusal(view["state"])
    return view


@router.get("/org/members")
async def list_members(user: PublicUser = Depends(get_employer_user)):
    """Who is in the caller's organisation.

    Readable by members as well as admins: knowing who else can see a
    candidate's submission is not a privileged fact, and the panel already
    names reviewers on every scorecard.
    """
    repo = get_repository()
    rows = await repo.find(USERS, where={"org_id": user.org_id})
    return {
        "members": sorted(
            (
                {
                    "id": r["id"],
                    "username": r.get("username"),
                    "full_name": r.get("full_name"),
                    "role": r.get("role"),
                    "is_you": r["id"] == user.id,
                }
                for r in rows
            ),
            key=lambda m: (m["role"] != "employer_admin", str(m["username"] or "")),
        )
    }


@router.get("/health")
async def health():
    return {"status": "healthy", "service": "auth"}
