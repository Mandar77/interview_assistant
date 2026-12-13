"""
Check a Supabase project before pointing the service at it.
Location: backend/db/preflight.py

Run:
    SUPABASE_URL=... SUPABASE_KEY=... python db/preflight.py

Why this exists
---------------
Switching `STORAGE_BACKEND=sql` on in production is a one-way moment on a
free tier with no rollback button, and two of the ways it goes wrong are
silent:

  * **The key is the wrong one.** Supabase hands out an `anon` key and a
    `service_role` key. schema.sql enables row-level security with no policy,
    which denies everything to `anon` by design -- so the anon key connects,
    authenticates, and reads nothing. The service comes up and every query
    returns empty.
  * **schema.sql was never run**, or was run in a different project. Then
    `documents` does not exist, and constructing the repository still
    succeeds, because construction makes no network call.

Either way the app starts, /readyz used to say ready, and every request
fails. This exercises the real round trip -- insert, read, filter, update,
delete -- against the real project, from the machine you are sitting at,
before anything in production changes.

It writes one row into the `documents` table under a `__preflight__`
collection and deletes it again. Nothing else is touched, and the collection
name is one no service uses.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sql_repository import SqlRepository, TABLE  # noqa: E402

COLLECTION = "__preflight__"

_passed = _failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passed, _failed
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


async def main() -> int:
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_KEY", "").strip()

    print("=" * 66)
    print("SUPABASE PREFLIGHT")
    print("=" * 66)

    if not url or not key:
        print("\nSet both before running:")
        print("  SUPABASE_URL   https://<project>.supabase.co")
        print("  SUPABASE_KEY   the service_role key, NOT the anon key")
        return 2

    # The host, never the key. This output is the kind of thing that gets
    # pasted into a chat window.
    print(f"\n  project: {url}")
    print(f"  key:     {len(key)} characters, ending {key[-4:]}")
    print()

    repo = SqlRepository(url, key)
    doc_id = f"preflight-{uuid.uuid4().hex[:12]}"

    reachable = await repo.healthcheck()
    check("the project answers and the documents table exists", reachable,
          f"GET {TABLE} failed -- run backend/db/schema.sql in the SQL editor, "
          "and check the URL is this project's")
    if not reachable:
        print("\nStopping: nothing below can work until that does.")
        return 1

    try:
        await repo.insert(COLLECTION, {"id": doc_id, "marker": "preflight", "n": 1})
        check("a row can be written", True)
    except Exception as exc:  # noqa: BLE001
        # The overwhelmingly likely cause, and the one worth naming: RLS is on
        # with no policy, so anon is refused every write by design.
        check("a row can be written", False,
              f"{type(exc).__name__} -- if this is a 401 or 403, the key is "
              "probably the anon key; schema.sql denies it everything on purpose")
        return 1

    try:
        got = await repo.get(COLLECTION, doc_id)
        check("and read back", got is not None and got["marker"] == "preflight", str(got))

        found = await repo.find(COLLECTION, where={"marker": "preflight"})
        check("and found by a field inside the document",
              any(d["id"] == doc_id for d in found), f"{len(found)} rows matched")

        updated = await repo.update(COLLECTION, doc_id, {"n": 2})
        check("and updated in place", updated is not None and updated["n"] == 2, str(updated))

        check("and counted", await repo.count(COLLECTION, where={"marker": "preflight"}) >= 1)
    finally:
        deleted = await repo.delete(COLLECTION, doc_id)
        check("and cleaned up after itself", deleted is True,
              f"leftover row {doc_id} in collection {COLLECTION}")

    print()
    print("=" * 66)
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    if not _failed:
        print()
        print("Safe to set on Render:  STORAGE_BACKEND=sql")
        print("                        SUPABASE_URL, SUPABASE_KEY (service_role)")
        print("Then watch /readyz -- it probes the database for real now.")
    print("=" * 66)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
