"""
Auth security primitives - password hashing + JWT issue/verify.
Location: backend/services/auth_service/security.py
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

import bcrypt
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from config.settings import settings

logger = logging.getLogger(__name__)


# Argon2id, at the OWASP Password Storage Cheat Sheet baseline.
#
# bcrypt was here before and is not broken -- but it is memory-light by design,
# which is exactly what commodity GPUs are good at. Argon2id is deliberately
# memory-hard: 19 MiB per hash makes a GPU's thousands of cores compete for
# bandwidth instead of running in parallel, and that is the whole point.
#
# The parameters are OWASP's baseline rather than higher ones chosen to look
# thorough: m=19MiB, t=2, p=1. On a free-tier instance with 512 MB, raising the
# memory cost turns concurrent logins into an out-of-memory risk -- a login
# endpoint that can be made to exhaust memory is a denial of service dressed up
# as hardening.
_hasher = PasswordHasher(
    memory_cost=19 * 1024,  # 19 MiB, expressed in KiB as the library wants
    time_cost=2,
    parallelism=1,
)


def _to_bytes(password: str) -> bytes:
    # bcrypt only uses the first 72 bytes; truncate explicitly to avoid the
    # ValueError raised by bcrypt 5.x on longer inputs. Still needed for
    # verifying hashes written before the Argon2 migration.
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    """Hash a new password with Argon2id."""
    return _hasher.hash(password)


def needs_rehash(password_hash: str) -> bool:
    """True when the stored hash is bcrypt, or Argon2 with stale parameters."""
    if not password_hash.startswith("$argon2"):
        return True
    try:
        return _hasher.check_needs_rehash(password_hash)
    except Exception:  # noqa: BLE001
        return True


def verify_password(password: str, password_hash: str) -> bool:
    """Verify against either an Argon2id hash or a legacy bcrypt one.

    Existing accounts keep working. The format is read from the hash itself
    rather than from a column, so there is no migration to run and no state to
    get wrong -- an Argon2 hash starts with "$argon2", a bcrypt one with "$2".

    Callers that can write should pair this with needs_rehash() to upgrade the
    stored hash on a successful login; see routes.login.
    """
    if not password_hash:
        return False

    try:
        if password_hash.startswith("$argon2"):
            _hasher.verify(password_hash, password)
            return True
        # Legacy bcrypt.
        return bcrypt.checkpw(_to_bytes(password), password_hash.encode("utf-8"))
    except VerifyMismatchError:
        # The ordinary wrong-password case. Not worth a log line at warning
        # level on every typo, and logging it at all risks a timing signal.
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("password verify failed: %s", type(e).__name__)
        return False


def create_access_token(
    subject: str,
    role: str,
    org_id: Optional[str] = None,
    expires_minutes: Optional[int] = None,
) -> str:
    """Issue a signed JWT for ``subject`` (user id)."""
    expire = datetime.utcnow() + timedelta(
        minutes=expires_minutes or settings.jwt_expire_minutes
    )
    payload = {
        "sub": subject,
        "role": role,
        "org_id": org_id,
        "exp": expire,
        "iat": datetime.utcnow(),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> Optional[dict]:
    """Return the JWT payload, or None if invalid/expired."""
    try:
        return jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError as e:
        logger.debug("JWT decode failed: %s", e)
        return None
