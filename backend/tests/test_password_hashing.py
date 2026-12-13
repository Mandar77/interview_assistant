"""
Password hashing and migration tests.
Location: backend/tests/test_password_hashing.py

Run: python tests/test_password_hashing.py

Hashes written before the Argon2id change are bcrypt. If verification of those
ever breaks, every existing account is locked out at once, with no error
anyone would notice until users complain -- so the legacy path needs a test
that outlives the memory of why it is there.

The migration test is the important one: it proves a bcrypt account logs in
AND that the stored hash is upgraded in place, which is what makes this a
migration rather than a permanent dual-format system.
"""

import asyncio
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

import bcrypt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
from db import get_repository  # noqa: E402
from services.auth_service.security import (  # noqa: E402
    hash_password,
    needs_rehash,
    verify_password,
)

client = TestClient(appmod.app)
PASSWORD = "correct-horse-battery-staple"
RUN = uuid.uuid4().hex[:8]

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    print("\n[HASH] Argon2id")
    h = hash_password(PASSWORD)
    check("new hashes are argon2id", h.startswith("$argon2id$"), h[:20])
    check("a correct password verifies", verify_password(PASSWORD, h))
    check("a wrong password does not", not verify_password("something-else-entirely", h))
    check("current hashes do not need rehashing", not needs_rehash(h))
    check("two hashes of the same password differ (salted)", hash_password(PASSWORD) != h)
    check("an empty stored hash is rejected, not crashed on", not verify_password(PASSWORD, ""))
    check("a malformed stored hash is rejected", not verify_password(PASSWORD, "not-a-hash"))

    print("\n[HASH] legacy bcrypt still works")
    legacy = bcrypt.hashpw(PASSWORD.encode()[:72], bcrypt.gensalt()).decode()
    check("bcrypt hashes still verify", verify_password(PASSWORD, legacy))
    check("bcrypt rejects a wrong password", not verify_password("nope-nope-nope-nope", legacy))
    check("bcrypt hashes are flagged for rehash", needs_rehash(legacy))

    print("\n[HASH] migration happens on login")
    email = f"legacy-{RUN}@example.com"
    username = f"legacy{RUN}"

    async def seed_bcrypt_user():
        repo = get_repository()
        await repo.insert(
            "users",
            {
                "id": f"user-{RUN}",
                "email": email,
                "username": username,
                "full_name": "Legacy User",
                "role": "candidate",
                "org_id": None,
                # Written the way the old code wrote it.
                "password_hash": bcrypt.hashpw(
                    PASSWORD.encode()[:72], bcrypt.gensalt()
                ).decode(),
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )

    async def stored_hash():
        return (await get_repository().get("users", f"user-{RUN}"))["password_hash"]

    asyncio.run(seed_bcrypt_user())
    before = asyncio.run(stored_hash())
    check("seeded account starts on bcrypt", before.startswith("$2"), before[:8])

    r = client.post(
        "/api/v1/auth/login", json={"email_or_username": email, "password": PASSWORD}
    )
    check("a bcrypt account can still log in", r.status_code == 200, r.text[:120])

    after = asyncio.run(stored_hash())
    check("the stored hash was upgraded to argon2id", after.startswith("$argon2id$"), after[:20])
    check("the upgraded hash verifies the same password", verify_password(PASSWORD, after))

    r2 = client.post(
        "/api/v1/auth/login", json={"email_or_username": email, "password": PASSWORD}
    )
    check("login still works after the upgrade", r2.status_code == 200, r2.text[:120])

    r3 = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": email, "password": "definitely-the-wrong-one"},
    )
    check("a wrong password is still refused after upgrade", r3.status_code == 401)

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
