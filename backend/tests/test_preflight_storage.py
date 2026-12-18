"""
Storage preflight: the checks an operator relies on before flipping the tier.
Location: backend/tests/test_preflight_storage.py

Run: python tests/test_preflight_storage.py

What this is guarding
---------------------
`db/preflight_storage.py` is the thing that says "safe to set
OBJECT_STORE_BACKEND=supabase". Nothing tested it, which is the wrong way
round: a preflight that is wrong is worse than no preflight, because it is
the only thing standing between a misconfigured bucket and every interview
recording the platform will ever take.

The check that matters most here is the bucket's visibility. A public bucket
passes every other check in the file -- upload, download, signed URL, delete
all succeed, and the signed URLs even work -- while serving every object to
anyone who has the path. And `file_ref` values travel to the candidate and to
every reviewer in ordinary API responses. So the failure mode is a preflight
that prints "Safe to set OBJECT_STORE_BACKEND=supabase" over a bucket that
publishes interview recordings to the internet.

Driven through `httpx.MockTransport`, the same seam and for the same reason
as tests/test_object_store.py: otherwise this ships untested against a live
project, which is how it got here.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

import asyncio  # noqa: E402

import httpx  # noqa: E402

from db.preflight_storage import (  # noqa: E402
    BUCKET_CREATED,
    BUCKET_EXISTS,
    BUCKET_FILE_SIZE_LIMIT,
    BUCKET_REFUSED,
    create_bucket,
    describe_bucket,
)
from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
_ran: set = set()

BASE = "https://proj.supabase.co"
SERVICE_KEY = "service-role-key"
BUCKET = "interview-artifacts"


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  PASS  {name}")
    else:
        _failed += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def run(coro):
    return asyncio.run(coro)


class FakeStorage:
    """A Supabase Storage that can be missing a bucket, or have a public one."""

    def __init__(self, buckets=None, key=SERVICE_KEY, create_status=200):
        # name -> record
        self.buckets = dict(buckets or {})
        self.key = key
        self.create_status = create_status
        self.created: list = []

    def transport(self):
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {self.key}":
            return httpx.Response(401, json={"message": "Invalid JWT"})

        path = request.url.path

        if path == "/storage/v1/bucket" and request.method == "POST":
            import json as _json

            body = _json.loads(request.content)
            if self.create_status in (200, 201):
                self.buckets[body["name"]] = {
                    "name": body["name"],
                    "public": body.get("public"),
                    "file_size_limit": body.get("file_size_limit"),
                }
                self.created.append(body)
                return httpx.Response(self.create_status, json={"name": body["name"]})
            return httpx.Response(
                self.create_status,
                json={"message": "new row violates row-level security policy"},
            )

        if path.startswith("/storage/v1/bucket/") and request.method == "GET":
            name = path.rsplit("/", 1)[-1]
            if name not in self.buckets:
                return httpx.Response(404, json={"message": "Bucket not found"})
            return httpx.Response(200, json=self.buckets[name])

        return httpx.Response(404, json={"message": "no route"})


def private(name=BUCKET):
    return {name: {"name": name, "public": False}}


def public(name=BUCKET):
    return {name: {"name": name, "public": True}}


# ===========================================================================
# describe_bucket
# ===========================================================================

def test_a_private_bucket_reports_itself_as_private():
    fake = FakeStorage(private())
    record = run(describe_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a private bucket reports public=False",
          record is not None and record.get("public") is False, repr(record))


def test_a_public_bucket_is_distinguishable_from_a_private_one():
    # The whole reason this returns the record rather than a bool. Both
    # buckets exist, both are reachable, and healthcheck() cannot tell them
    # apart -- but one of them serves every interview recording to anyone
    # with the path.
    fake = FakeStorage(public())
    record = run(describe_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a public bucket reports public=True",
          record is not None and record.get("public") is True, repr(record))


def test_a_missing_bucket_is_none_not_an_empty_record():
    fake = FakeStorage({})
    record = run(describe_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a missing bucket describes as None", record is None, repr(record))


def test_a_rejected_key_is_none_rather_than_a_crash():
    fake = FakeStorage(private(), key="a-different-key")
    record = run(describe_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a 401 describes as None", record is None, repr(record))


# ===========================================================================
# create_bucket
# ===========================================================================

def test_a_missing_bucket_is_created():
    fake = FakeStorage({})
    status, _ = run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a missing bucket is created", status == BUCKET_CREATED, status)
    check("and it exists afterwards", BUCKET in fake.buckets, repr(fake.buckets))


def test_the_created_bucket_is_private():
    # The single most important line in this file. Supabase's own dialog
    # offers a public bucket, and public is not recoverable after the fact
    # for objects already fetched and cached.
    fake = FakeStorage({})
    run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("the bucket is created private",
          fake.created and fake.created[0].get("public") is False,
          repr(fake.created))


def test_the_created_bucket_caps_object_size():
    fake = FakeStorage({})
    run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("the bucket carries a size limit",
          fake.created and fake.created[0].get("file_size_limit") == BUCKET_FILE_SIZE_LIMIT,
          repr(fake.created))


def test_the_size_limit_clears_the_apps_own_caps():
    # A bucket limit under the app's limit turns an accepted upload into a
    # failure at the last hop. 25 MB is MAX_AUDIO_BYTES; documents stop at 10.
    from utils.uploads import MAX_DOCUMENT_BYTES

    check("the bucket limit is not below what the app accepts",
          BUCKET_FILE_SIZE_LIMIT >= MAX_DOCUMENT_BYTES,
          f"bucket {BUCKET_FILE_SIZE_LIMIT} < documents {MAX_DOCUMENT_BYTES}")


def test_creating_an_existing_bucket_is_not_an_error():
    # The first thing anyone does after a failed run is run it again.
    fake = FakeStorage(private())
    status, _ = run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("an existing bucket is left alone", status == BUCKET_EXISTS, status)
    check("and nothing was posted", fake.created == [], repr(fake.created))


def test_an_existing_public_bucket_is_not_silently_made_private():
    # create_bucket must not paper over it: the operator has to see the
    # failure, because the objects already in a public bucket may have been
    # fetched and cached by anyone.
    fake = FakeStorage(public())
    status, _ = run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("an existing public bucket is reported as existing, not fixed",
          status == BUCKET_EXISTS, status)
    check("and it is still public, for the privacy check to catch",
          fake.buckets[BUCKET]["public"] is True, repr(fake.buckets))


def test_a_conflict_counts_as_existing():
    fake = FakeStorage({}, create_status=409)
    status, _ = run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a 409 is treated as already there", status == BUCKET_EXISTS, status)


def test_an_anon_key_is_refused_with_the_servers_reason():
    # What an anon key actually does: the POST comes back 400 with the RLS
    # message. Inventing a vaguer sentence here would lose the only part an
    # operator can act on.
    fake = FakeStorage({}, create_status=400)
    status, detail = run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("a refused creation says so", status == BUCKET_REFUSED, status)
    check("and passes on the server's reason",
          "row-level security" in detail, repr(detail))


def test_a_refusal_does_not_claim_a_bucket():
    fake = FakeStorage({}, create_status=400)
    run(create_bucket(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()))
    check("nothing is recorded as created", fake.created == [], repr(fake.created))


if __name__ == "__main__":
    print("=" * 62)
    print("STORAGE PREFLIGHT -- the checks before the tier changes")
    print("=" * 62)

    test_a_private_bucket_reports_itself_as_private()
    test_a_public_bucket_is_distinguishable_from_a_private_one()
    test_a_missing_bucket_is_none_not_an_empty_record()
    test_a_rejected_key_is_none_rather_than_a_crash()
    test_a_missing_bucket_is_created()
    test_the_created_bucket_is_private()
    test_the_created_bucket_caps_object_size()
    test_the_size_limit_clears_the_apps_own_caps()
    test_creating_an_existing_bucket_is_not_an_error()
    test_an_existing_public_bucket_is_not_silently_made_private()
    test_a_conflict_counts_as_existing()
    test_an_anon_key_is_refused_with_the_servers_reason()
    test_a_refusal_does_not_claim_a_bucket()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
