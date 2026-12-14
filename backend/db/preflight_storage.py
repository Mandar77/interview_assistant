"""
Check a Supabase Storage bucket before pointing the service at it.
Location: backend/db/preflight_storage.py

Run:
    SUPABASE_URL=... SUPABASE_KEY=... OBJECT_STORE_BUCKET=... \
        python db/preflight_storage.py

Why this exists
---------------
Same reasoning as `db/preflight.py`, which this deliberately mirrors.
Constructing a `SupabaseObjectStore` proves only that a URL, a key and a
bucket name were set -- it makes no network call. So the two ways switching
`OBJECT_STORE_BACKEND=supabase` on goes wrong are both silent until the first
real upload:

  * **The bucket was never created.** Supabase does not create one for you,
    and the project having Storage enabled is not the same as the bucket
    existing. Every put then fails.
  * **The key is the `anon` key.** A private bucket denies it everything, so
    the service authenticates successfully and can read nothing.

This does the real round trip -- upload, download and compare the bytes, sign
a URL and fetch it the way a browser would, delete, and confirm it is gone --
against the real bucket, from the machine you are sitting at, before anything
in production changes.

It writes one object under a `__preflight__/` prefix and deletes it again.
Nothing else is touched.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from db.object_store import ObjectNotFound, SupabaseObjectStore  # noqa: E402

PREFIX = "__preflight__"

_passed = _failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passed, _failed
    if ok:
        _passed += 1
        print(f"  PASS  {name}")
    else:
        _failed += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


async def main() -> int:
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_KEY", "")
    bucket = os.environ.get("OBJECT_STORE_BUCKET", "interview-artifacts")

    if not url or not key:
        print("SUPABASE_URL and SUPABASE_KEY must both be set.")
        return 2

    print("=" * 62)
    print(f"STORAGE PREFLIGHT -- bucket {bucket!r}")
    print("=" * 62)

    store = SupabaseObjectStore(url, key, bucket)
    key_path = f"{PREFIX}/{uuid.uuid4()}.bin"
    # Deliberately not valid UTF-8: an object store that quietly re-encodes
    # what it is given would corrupt a recording and nothing would notice.
    payload = b"\x89PNG\r\n\x1a\n preflight \xff\xfe\x00 bytes"

    reachable = await store.healthcheck()
    check("the bucket exists and the key reaches it", reachable,
          f"GET /storage/v1/bucket/{bucket} did not return 200. Either the "
          f"bucket does not exist, or SUPABASE_KEY is not the service_role key.")
    if not reachable:
        print("\nStopping: nothing below can succeed.")
        return 1

    try:
        await store.put(key_path, payload, content_type="application/octet-stream")
        check("upload", True)
    except Exception as exc:  # noqa: BLE001
        check("upload", False, f"{type(exc).__name__}: {exc}")
        return 1

    try:
        got = await store.get(key_path)
        check("download returns the same bytes", got == payload,
              f"sent {len(payload)} bytes, got {len(got)}")
    except Exception as exc:  # noqa: BLE001
        check("download returns the same bytes", False, f"{type(exc).__name__}: {exc}")

    try:
        signed = await store.signed_url(key_path, expires_in=60)
        check("a signed URL is absolute", bool(signed) and signed.startswith("http"),
              f"got {signed!r} -- a relative path would resolve against the "
              "frontend's own origin in a browser")
        if signed and signed.startswith("http"):
            # Fetch it with no credentials at all, which is the point of it.
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(signed)
            check("the signed URL serves the object without a key",
                  resp.status_code == 200 and resp.content == payload,
                  f"HTTP {resp.status_code}, {len(resp.content)} bytes")
    except Exception as exc:  # noqa: BLE001
        check("a signed URL is absolute", False, f"{type(exc).__name__}: {exc}")

    try:
        await store.delete(key_path)
        check("delete", True)
    except Exception as exc:  # noqa: BLE001
        check("delete", False, f"{type(exc).__name__}: {exc}")

    try:
        await store.get(key_path)
        check("the object is gone after delete", False, "it is still readable")
    except ObjectNotFound:
        check("the object is gone after delete", True)
    except Exception as exc:  # noqa: BLE001
        check("the object is gone after delete", False, f"{type(exc).__name__}: {exc}")

    try:
        # Must not raise: retention sweeps re-run over keys already removed.
        await store.delete(key_path)
        check("deleting a missing object is not an error", True)
    except Exception as exc:  # noqa: BLE001
        check("deleting a missing object is not an error", False,
              f"{type(exc).__name__}: {exc}")

    print("\n" + "=" * 62)
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    if _failed == 0:
        print("Safe to set OBJECT_STORE_BACKEND=supabase.")
    print("=" * 62)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
