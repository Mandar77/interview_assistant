"""
Check a Supabase Storage bucket before pointing the service at it.
Location: backend/db/preflight_storage.py

Run:
    SUPABASE_URL=... SUPABASE_KEY=... OBJECT_STORE_BUCKET=... \
        python db/preflight_storage.py [--create]

`--create` makes the bucket first if it is not there, private, with a size
limit. Without it the script only reports.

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

  * **The bucket is public.** This one is worse than a failure, because
    everything below passes. Supabase's create-bucket dialog has a "Public
    bucket" switch, and a public bucket serves every object to anyone who has
    the path -- while `file_ref` values travel to the candidate and to every
    reviewer in ordinary API responses. The signed URLs the app mints would
    still work, and would be pointless. So the bucket's visibility is checked
    rather than assumed.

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

# The larger of the app's two upload caps (MAX_AUDIO_BYTES in utils/uploads.py;
# documents stop at 10 MB). Set on the bucket as well as in the app so a
# request that somehow bypasses the service cannot fill the free tier.
BUCKET_FILE_SIZE_LIMIT = 25 * 1024 * 1024

# Deliberately no allowed_mime_types. The app sniffs the bytes of every upload
# and is the right place for that rule; duplicating it here means a type added
# to utils/uploads.py starts failing at the bucket instead, months later, with
# an error that names neither file.

BUCKET_CREATED = "created"
BUCKET_EXISTS = "exists"
BUCKET_REFUSED = "refused"


async def describe_bucket(url: str, key: str, bucket: str, *, transport=None):
    """The bucket's record, or None if it is missing or out of reach.

    Separate from `SupabaseObjectStore.healthcheck`, which answers only yes or
    no. The body carries `public`, and that is the field worth reading.
    """
    auth = {"apikey": key, "Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(timeout=30.0, transport=transport) as client:
        resp = await client.get(
            f"{url.rstrip('/')}/storage/v1/bucket/{bucket}", headers=auth
        )
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


async def create_bucket(url: str, key: str, bucket: str, *, transport=None):
    """Make the bucket, private. Returns (status, detail).

    Idempotent: a bucket that is already there is not an error, because the
    first thing anyone does after a failed run is run it again.
    """
    existing = await describe_bucket(url, key, bucket, transport=transport)
    if existing is not None:
        return BUCKET_EXISTS, ""

    auth = {"apikey": key, "Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(timeout=30.0, transport=transport) as client:
        resp = await client.post(
            f"{url.rstrip('/')}/storage/v1/bucket",
            headers=auth,
            json={
                "id": bucket,
                "name": bucket,
                "public": False,
                "file_size_limit": BUCKET_FILE_SIZE_LIMIT,
            },
        )
    if resp.status_code in (200, 201):
        return BUCKET_CREATED, ""
    if resp.status_code == 409:
        # Raced, or exists but the GET above could not see it -- which is what
        # an anon key looks like. Let the checks below say which.
        return BUCKET_EXISTS, ""
    # The body names the reason ("new row violates row-level security
    # policy" for an anon key) and contains nothing about any person.
    return BUCKET_REFUSED, f"HTTP {resp.status_code}: {resp.text[:200]}"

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
    if "your-project" in url or len(key) < 40:
        print("SUPABASE_URL or SUPABASE_KEY still looks like the example value.")
        print("backend/.env ships as a copy of .env.example; fill in the real")
        print("project URL and the service_role key before running this.")
        return 2

    print("=" * 62)
    print(f"STORAGE PREFLIGHT -- bucket {bucket!r}")
    print("=" * 62)

    if "--create" in sys.argv[1:]:
        status, detail = await create_bucket(url, key, bucket)
        if status == BUCKET_CREATED:
            print(f"  MADE  bucket {bucket!r}, private, "
                  f"{BUCKET_FILE_SIZE_LIMIT // (1024 * 1024)} MB limit")
        elif status == BUCKET_EXISTS:
            print(f"  KEPT  bucket {bucket!r} already exists")
        else:
            print(f"  FAIL  could not create bucket {bucket!r}")
            print(f"        {detail}")
            return 1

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
        print("Run again with --create to make the bucket.")
        return 1

    # Before the round trip, because every check below passes just as happily
    # against a public bucket, and a public bucket is the one misconfiguration
    # here that is worse than an outage.
    record = await describe_bucket(url, key, bucket)
    check("the bucket is private", record is not None and record.get("public") is False,
          f"the bucket reports public={None if record is None else record.get('public')!r}. "
          "Every object in it is then readable by anyone holding the path, and "
          "file_ref values are returned to candidates and reviewers in ordinary "
          "API responses. Turn off public access on this bucket; the signed URLs "
          "the app mints are what is meant to grant access.")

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
