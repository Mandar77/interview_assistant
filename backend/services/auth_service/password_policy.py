"""
Password policy.
Location: backend/services/auth_service/password_policy.py

Implements NIST SP 800-63B-4 (final July 2025) as it applies here.

The rules that matter and why each one is what it is:

* **15 characters minimum.** 800-63B-4 allows 8 only when a second factor is
  enforced. This deployment has no MFA, so it is password-only and the floor is
  15. Raising the floor is worth far more than any composition rule.

* **No composition rules.** No "must contain a digit and a symbol". They push
  users toward `Password1!` and measurably reduce entropy. 800-63B-4 removed
  them deliberately.

* **No expiry.** Forced rotation produces `Summer2026` then `Summer2027`.
  Rotate on evidence of compromise, never on a calendar.

* **72-byte ceiling.** bcrypt hashes only the first 72 bytes, silently. Without
  a cap, two different long passwords can authenticate each other, which is a
  real (if narrow) auth bypass. 72 bytes still clears 800-63B-4's "accept at
  least 64 characters" for any ASCII password.

* **Breach blocklist.** Checked against Have I Been Pwned using k-anonymity:
  only the first five characters of the SHA-1 hash leave this process, so the
  password itself is never transmitted and HIBP cannot learn which hash was
  being asked about. Network failures fail *open* with a warning -- an outage
  at a third party must not take signup down -- but the local list below always
  applies, so there is a floor even when the API is unreachable.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

MIN_LENGTH = 15
MAX_BYTES = 72  # bcrypt's hard limit; see module docstring
HIBP_TIMEOUT_SECONDS = 2.0

# Checked before the network call so there is always a floor, and so the
# obvious cases never cost a round trip. Deliberately short: HIBP covers
# breadth, this covers availability.
_COMMON = frozenset(
    {
        "password", "123456", "123456789", "12345678", "qwerty", "abc123",
        "password1", "password123", "iloveyou", "admin", "welcome",
        "monkey", "dragon", "letmein", "football", "baseball", "sunshine",
        "princess", "qwerty123", "1q2w3e4r", "changeme", "secret",
        "passw0rd", "p@ssw0rd", "qwertyuiop", "asdfghjkl", "zxcvbnm",
        "interviewassistant", "interview123",
    }
)


class PasswordRejected(ValueError):
    """Raised with a message intended to be shown to the user."""


def _normalise(password: str) -> str:
    # Unicode is allowed, and so are spaces. Only the outer whitespace goes,
    # because it is almost always a paste artefact rather than intent.
    return password.strip()


async def _in_breach_corpus(password: str) -> Optional[bool]:
    """True/False from HIBP, or None when the service could not be reached.

    k-anonymity: send the first 5 hex characters of the SHA-1, receive every
    suffix sharing that prefix, and match locally. The full hash never leaves
    this process.
    """
    # CodeQL flags this as py/weak-sensitive-data-hashing. SHA-1 here is not
    # a password hash -- that is Argon2id, in auth_service/security.py.
    # It is the wire format Have I Been Pwned's range API requires: the
    # caller sends the first five hex characters of the SHA-1 and matches
    # the returned suffixes locally. The digest never leaves this process
    # and is never stored. Using a stronger hash here would simply not
    # work, because the service indexes SHA-1.
    digest = hashlib.sha1(  # noqa: S324  # nosec  # codeql[py/weak-sensitive-data-hashing]
        password.encode("utf-8")
    ).hexdigest().upper()
    prefix, suffix = digest[:5], digest[5:]
    try:
        async with httpx.AsyncClient(timeout=HIBP_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                f"https://api.pwnedpasswords.com/range/{prefix}",
                headers={"Add-Padding": "true"},  # uniform response size
            )
        if resp.status_code != 200:
            logger.warning("HIBP returned %s; skipping breach check", resp.status_code)
            return None
        for line in resp.text.splitlines():
            candidate, _, _count = line.partition(":")
            if candidate.strip().upper() == suffix:
                return True
        return False
    except Exception as exc:  # noqa: BLE001 - any transport failure fails open
        logger.warning("HIBP unreachable (%s); skipping breach check", exc)
        return None


async def validate_password(password: str, *, check_breaches: bool = True) -> str:
    """Return the normalised password, or raise :class:`PasswordRejected`."""
    pw = _normalise(password)

    if len(pw) < MIN_LENGTH:
        raise PasswordRejected(
            f"Password must be at least {MIN_LENGTH} characters. "
            "A passphrase of a few unrelated words is easier to remember and "
            "much harder to guess than a short password with symbols in it."
        )

    encoded = pw.encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise PasswordRejected(
            f"Password must be at most {MAX_BYTES} bytes "
            f"({MAX_BYTES} ASCII characters; fewer if you use emoji or accents). "
            "Anything beyond that is ignored by the hashing algorithm."
        )

    if pw.lower() in _COMMON:
        raise PasswordRejected(
            "That password is among the most commonly used ones and would be "
            "guessed almost immediately. Please choose another."
        )

    if check_breaches and await _in_breach_corpus(pw):
        raise PasswordRejected(
            "That password has appeared in a known data breach, so it is already "
            "on attackers' lists regardless of how strong it looks. "
            "Please choose another."
        )

    return pw
