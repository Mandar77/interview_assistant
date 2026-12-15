"""
Object storage: one contract, two backends, neither of them trusted.
Location: backend/tests/test_object_store.py

Run: python tests/test_object_store.py

What this is guarding
---------------------
`db/object_store.py` is new, and the thing it stores is interview recordings:
bytes that are expensive to produce, impossible to reproduce, and about a
named person. The failure modes that matter are all quiet ones -- bytes that
come back subtly different, a key that escapes the bucket, a "signed URL"
that is not a URL, a delete that throws on the second pass and halts a
retention sweep.

Both implementations run the SAME contract below. A behaviour only one of them
has is a test failure here rather than a surprise when the tier changes.
`SupabaseObjectStore` is driven through an in-memory `httpx.MockTransport`
standing in for the Storage API, so it is exercised without a live project --
otherwise it would ship untested, which is how `db/sql_repository.py` sat
unwritten behind a setting that claimed it worked.

The fake is not a yes-man: it checks the Authorization header, 409s a
non-upsert overwrite, 400s a missing object the way Supabase does, and returns
`signedURL` as a RELATIVE path, which is what the real API does and what the
client has to fix up.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

import asyncio  # noqa: E402
import pathlib  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from urllib.parse import unquote  # noqa: E402

import json  # noqa: E402

import httpx  # noqa: E402

from db.object_store import (  # noqa: E402
    MAX_SIGNED_URL_SECONDS,
    LocalObjectStore,
    ObjectNotFound,
    ObjectStoreUnavailable,
    SupabaseObjectStore,
    safe_key,
)
from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
_ran: set = set()

SERVICE_KEY = "service-role-key-for-the-fake"
BUCKET = "interview-artifacts"
BASE = "https://example-project.supabase.co"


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


_skipped = 0


def _link_dir(target, link) -> bool:
    """Make `link` point at `target`. True if it worked.

    os.symlink needs Developer Mode or admin on Windows and usually fails, so
    fall back to a directory junction, which needs neither and which
    Path.resolve() follows just the same. Without this the one test that can
    reach the containment branch would only ever run on CI.
    """
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name != "nt":
        return False
    try:
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                              capture_output=True, timeout=30)
        return done.returncode == 0 and pathlib.Path(link).exists()
    except (OSError, subprocess.SubprocessError):
        return False


def skip(name, why):
    """Record a check this platform cannot make. Not a pass.

    Counted and printed separately so it cannot be mistaken for coverage. CI
    runs on Linux, where nothing below is skipped.
    """
    global _skipped
    note_caller(_ran)
    _skipped += 1
    print(f"  SKIP  {name} -- {why}")


# ===========================================================================
# A fake Supabase Storage that behaves like the real one where it matters
# ===========================================================================

class FakeStorage:
    def __init__(self, bucket=BUCKET, key=SERVICE_KEY):
        self.objects: dict = {}
        self.bucket = bucket
        self.key = key
        self.requests: list = []

    def transport(self):
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(
            (request.method, path, dict(request.headers), request.content)
        )

        if request.headers.get("Authorization") != f"Bearer {self.key}":
            return httpx.Response(401, json={"message": "Invalid JWT"})

        if path.startswith("/storage/v1/bucket/"):
            name = unquote(path.rsplit("/", 1)[-1])
            if name != self.bucket:
                return httpx.Response(404, json={"message": "Bucket not found"})
            return httpx.Response(200, json={"name": name, "public": False})

        if path.startswith("/storage/v1/object/sign/"):
            rest = path[len("/storage/v1/object/sign/"):]
            bucket, _, obj = rest.partition("/")
            obj = unquote(obj)
            if unquote(bucket) != self.bucket or obj not in self.objects:
                return httpx.Response(400, json={"message": "Object not found"})
            # The real API returns a PATH, not an absolute URL.
            return httpx.Response(200, json={
                "signedURL": f"/object/sign/{bucket}/{obj}?token=fake-token"
            })

        if path.startswith("/storage/v1/object/"):
            rest = path[len("/storage/v1/object/"):]
            bucket, _, obj = rest.partition("/")
            obj = unquote(obj)
            if unquote(bucket) != self.bucket:
                return httpx.Response(404, json={"message": "Bucket not found"})

            if request.method == "POST":
                if obj in self.objects and request.headers.get("x-upsert") != "true":
                    return httpx.Response(409, json={"message": "Duplicate"})
                self.objects[obj] = (
                    request.content,
                    request.headers.get("Content-Type", ""),
                )
                return httpx.Response(200, json={"Id": "x", "Key": f"{bucket}/{obj}"})

            if request.method == "GET":
                if obj not in self.objects:
                    return httpx.Response(400, json={"message": "Object not found"})
                body, ctype = self.objects[obj]
                return httpx.Response(200, content=body,
                                      headers={"Content-Type": ctype})

            if request.method == "DELETE":
                if obj not in self.objects:
                    return httpx.Response(400, json={"message": "Object not found"})
                del self.objects[obj]
                return httpx.Response(200, json={"message": "Successfully deleted"})

        return httpx.Response(404, json={"message": "no route"})


def supabase_store(fake=None):
    fake = fake or FakeStorage()
    return SupabaseObjectStore(BASE, SERVICE_KEY, BUCKET, transport=fake.transport()), fake


def local_store():
    return LocalObjectStore(tempfile.mkdtemp(prefix="objstore-"))


# ===========================================================================
# The shared contract
# ===========================================================================

#: Deliberately not valid UTF-8. A store that re-encodes what it is handed
#: would corrupt a recording, and a text payload would never show it.
PAYLOAD = b"\x89PNG\r\n\x1a\n recording \xff\xfe\x00 bytes"


async def contract(store, label):
    """Collects results rather than asserting them.

    `check` attributes an assertion to the test function on the call stack, and
    from inside a coroutine driven by asyncio.run the real test frame is far
    too deep to find -- so both contract tests were reported as "defined but
    never runs" while in fact passing. Returning the results and asserting them
    in the caller's own frame fixes the attribution without weakening the
    guard, which was right to complain.
    """
    results = []

    def record(name, ok, detail=""):
        results.append((f"[{label}] {name}", ok, detail))

    key = "attempts/abc-123/answer-1.webm"

    returned = await store.put(key, PAYLOAD, content_type="video/webm")
    record(f"put returns the normalised key", returned == key, repr(returned))

    got = await store.get(key)
    record(f"the bytes come back byte-identical", got == PAYLOAD,
          f"{len(PAYLOAD)} in, {len(got)} out")

    # A second write to the same key must win, not 409 -- uploads get retried.
    await store.put(key, b"replaced", content_type="video/webm")
    record(f"a repeated put overwrites", await store.get(key) == b"replaced")

    await store.delete(key)
    try:
        await store.get(key)
        record(f"get after delete raises ObjectNotFound", False,
              "it still read something")
    except ObjectNotFound:
        record(f"get after delete raises ObjectNotFound", True)

    # Retention sweeps re-run. A second delete must not halt one.
    await store.delete(key)
    record(f"deleting a missing object is not an error", True)

    try:
        await store.get("never/written.bin")
        record(f"get of an unknown key raises ObjectNotFound", False)
    except ObjectNotFound:
        record(f"get of an unknown key raises ObjectNotFound", True)

    record(f"healthcheck passes when it is configured properly",
          await store.healthcheck() is True)

    return results


def test_the_contract_holds_for_local_disk():
    store = local_store()
    try:
        for name, ok, detail in run(contract(store, "local")):
            check(name, ok, detail)
    finally:
        shutil.rmtree(store._root, ignore_errors=True)


def test_the_contract_holds_for_supabase():
    store, _ = supabase_store()
    for name, ok, detail in run(contract(store, "supabase")):
        check(name, ok, detail)


# ===========================================================================
# Keys that try to leave the bucket
# ===========================================================================

ESCAPES = [
    # A Windows drive letter is the one that does not look like traversal.
    # posixpath.normpath knows nothing about drives, so "C:/evil" survives
    # normalisation untouched -- and pathlib treats it as absolute, so
    # root / "C:/evil" DISCARDS the root entirely and yields C:/evil.
    #
    # LocalObjectStore._path catches it afterwards by checking containment,
    # which is why the containment branch is not the belt-and-braces it looks
    # like. CodeQL's py/path-injection alert on this file is what prompted
    # checking; it was right that safe_key alone did not hold on Windows.
    "C:/evil.bin",
    "D:/somewhere/else.bin",
    "C:relative.bin",
    "a:b",
    "../etc/passwd",
    "a/../../b",
    "/absolute/path",
    "..",
    "attempts/../../secrets",
    "a\\..\\b",
    "nul\x00byte",
    "",
]


def test_a_key_cannot_escape_the_bucket():
    for bad in ESCAPES:
        try:
            safe_key(bad)
            check(f"safe_key rejects {bad!r}", False, "it was accepted")
        except (ValueError, TypeError):
            check(f"safe_key rejects {bad!r}", True)


def test_an_empty_or_non_string_key_says_so_precisely():
    """Rejection is not enough; the message has to be usable.

    Without its own branch, "" still gets refused -- normpath turns it into
    "." which the escape check catches -- but the error then reads "object key
    escapes the bucket: ''", which sends whoever hits it looking for a
    traversal bug that is not there.
    """
    for bad, want in (("", "non-empty"), (None, "non-empty"), (b"bytes", "non-empty")):
        try:
            safe_key(bad)
            check(f"safe_key rejects {bad!r}", False, "it was accepted")
        except (ValueError, TypeError) as exc:
            check(f"safe_key rejects {bad!r} with a message that names the cause",
                  want in str(exc), f"said {str(exc)!r}")


def test_a_normal_key_survives_unchanged():
    for good in ("a.bin", "attempts/1/answer.webm", "a/b/c/d.mp4"):
        check(f"safe_key keeps {good!r}", safe_key(good) == good, repr(safe_key(good)))


def test_neither_backend_writes_outside_its_root():
    store = local_store()
    try:
        for bad in ("../escaped.bin", "a/../../escaped.bin"):
            try:
                run(store.put(bad, b"x"))
                check(f"local put refuses {bad!r}", False, "it wrote the file")
            except (ValueError, TypeError):
                check(f"local put refuses {bad!r}", True)
    finally:
        shutil.rmtree(store._root, ignore_errors=True)

    sup, fake = supabase_store()
    for bad in ("../escaped.bin", "a/../../escaped.bin"):
        try:
            run(sup.put(bad, b"x"))
            check(f"supabase put refuses {bad!r}", False, "it sent the request")
        except (ValueError, TypeError):
            check(f"supabase put refuses {bad!r}", True)
    check("no escaping request ever reached the API", fake.requests == [],
          f"{len(fake.requests)} requests were sent")


# ===========================================================================
# Signed URLs -- the one place the two backends honestly differ
# ===========================================================================

def test_a_symlink_cannot_smuggle_a_write_out_of_the_root():
    """The one escape safe_key cannot see.

    safe_key guarantees a relative key with no '..', so the only way left out
    of the store root is a symlink sitting inside it -- which resolves to
    somewhere else entirely and is invisible in the key. That is why _path
    re-checks containment AFTER resolving, and this is the only test that can
    reach that branch.
    """
    store = local_store()
    outside = tempfile.mkdtemp(prefix="objstore-outside-")
    try:
        link = store._root / "escape"
        if not _link_dir(outside, link):
            skip("a symlink cannot smuggle a write out of the root",
                 "this OS would not create one")
            return

        try:
            run(store.put("escape/stolen.bin", b"x"))
            check("a write through a symlink is refused", False,
                  f"it wrote into {outside}")
        except ValueError:
            check("a write through a symlink is refused", True)

        check("nothing was written outside the root",
              not list(pathlib.Path(outside).iterdir()),
              f"{outside} is not empty")
    finally:
        shutil.rmtree(outside, ignore_errors=True)
        shutil.rmtree(store._root, ignore_errors=True)


def test_a_signed_url_is_absolute():
    """The API returns a path. Handing that to a browser points it at the
    frontend's own origin, where there is no such route."""
    store, _ = supabase_store()
    run(store.put("a/b.webm", PAYLOAD))
    url = run(store.signed_url("a/b.webm", expires_in=60))
    check("the signed URL is absolute", (url or "").startswith(f"{BASE}/storage/v1/"),
          repr(url))
    check("it keeps the token the API issued", "token=fake-token" in (url or ""),
          repr(url))


def test_signing_an_object_that_is_not_there_raises():
    store, _ = supabase_store()
    try:
        run(store.signed_url("never/written.bin"))
        check("signing a missing object raises ObjectNotFound", False)
    except ObjectNotFound:
        check("signing a missing object raises ObjectNotFound", True)


def test_the_signed_url_lifetime_is_capped():
    """Asserts what was SENT, not what the constant says.

    An earlier version of this checked only that MAX_SIGNED_URL_SECONDS was
    604800, which would pass just as happily if signed_url ignored the cap
    altogether -- the test and the bug would never meet.
    """
    store, fake = supabase_store()
    run(store.put("a/b.webm", PAYLOAD))
    run(store.signed_url("a/b.webm", expires_in=10 * 365 * 24 * 3600))

    sent = [r for r in fake.requests if r[1].startswith("/storage/v1/object/sign/")]
    check("a sign request was actually made", len(sent) == 1, str(len(sent)))
    body = json.loads(sent[0][3] or b"{}")
    # 7 days, pinned as a literal on purpose.
    check("a ten-year request is capped to seven days on the wire",
          body.get("expiresIn") == 604800, repr(body))
    check("the cap constant agrees", MAX_SIGNED_URL_SECONDS == 604800,
          str(MAX_SIGNED_URL_SECONDS))


def test_a_short_signed_url_lifetime_is_left_alone():
    """The cap must be a ceiling, not a replacement."""
    store, fake = supabase_store()
    run(store.put("a/b.webm", PAYLOAD))
    run(store.signed_url("a/b.webm", expires_in=90))
    sent = [r for r in fake.requests if r[1].startswith("/storage/v1/object/sign/")]
    body = json.loads(sent[0][3] or b"{}")
    check("a 90-second request is sent as 90 seconds",
          body.get("expiresIn") == 90, repr(body))


def test_local_disk_admits_it_cannot_sign():
    store = local_store()
    try:
        run(store.put("a/b.webm", PAYLOAD))
        check("local signed_url returns None rather than a fake URL",
              run(store.signed_url("a/b.webm")) is None)
    finally:
        shutil.rmtree(store._root, ignore_errors=True)


# ===========================================================================
# Misconfiguration, which is the whole reason /readyz probes this
# ===========================================================================

def test_the_wrong_key_fails_the_healthcheck():
    fake = FakeStorage(key="the-real-service-role-key")
    store = SupabaseObjectStore(BASE, "the-anon-key", BUCKET, transport=fake.transport())
    check("a rejected key fails the healthcheck", run(store.healthcheck()) is False)


def test_a_missing_bucket_fails_the_healthcheck():
    fake = FakeStorage(bucket="a-bucket-that-exists")
    store = SupabaseObjectStore(BASE, SERVICE_KEY, "a-bucket-nobody-created",
                                transport=fake.transport())
    check("a missing bucket fails the healthcheck", run(store.healthcheck()) is False)


def test_missing_configuration_refuses_to_construct():
    for url, key, bucket, why in (
        ("", SERVICE_KEY, BUCKET, "no URL"),
        (BASE, "", BUCKET, "no key"),
        (BASE, SERVICE_KEY, "", "no bucket"),
    ):
        try:
            SupabaseObjectStore(url, key, bucket)
            check(f"construction refuses {why}", False, "it constructed anyway")
        except ObjectStoreUnavailable:
            check(f"construction refuses {why}", True)


def test_an_unknown_backend_name_is_refused():
    """A typo in OBJECT_STORE_BACKEND must not quietly mean 'local'. That is
    exactly how STORAGE_BACKEND=sql wrote to an ephemeral disk for weeks."""
    from config.settings import settings
    import db.object_store as mod

    original = settings.object_store_backend
    try:
        settings.object_store_backend = "supabse"  # a plausible typo
        try:
            mod.build_from_settings()
            check("a misspelled backend raises rather than falling back", False,
                  "it fell back silently")
        except ObjectStoreUnavailable:
            check("a misspelled backend raises rather than falling back", True)

        settings.object_store_backend = "local"
        check("'local' builds a LocalObjectStore",
              isinstance(mod.build_from_settings(), LocalObjectStore))
    finally:
        settings.object_store_backend = original


def test_the_content_type_reaches_the_api():
    store, fake = supabase_store()
    run(store.put("a/b.webm", PAYLOAD, content_type="video/webm"))
    check("the stored object kept its content type",
          fake.objects["a/b.webm"][1] == "video/webm",
          repr(fake.objects["a/b.webm"][1]))


if __name__ == "__main__":
    print("=" * 62)
    print("OBJECT STORE -- one contract, two backends")
    print("=" * 62)

    test_the_contract_holds_for_local_disk()
    test_the_contract_holds_for_supabase()
    test_a_key_cannot_escape_the_bucket()
    test_an_empty_or_non_string_key_says_so_precisely()
    test_a_normal_key_survives_unchanged()
    test_neither_backend_writes_outside_its_root()
    test_a_symlink_cannot_smuggle_a_write_out_of_the_root()
    test_a_signed_url_is_absolute()
    test_signing_an_object_that_is_not_there_raises()
    test_the_signed_url_lifetime_is_capped()
    test_a_short_signed_url_lifetime_is_left_alone()
    test_local_disk_admits_it_cannot_sign()
    test_the_wrong_key_fails_the_healthcheck()
    test_a_missing_bucket_fails_the_healthcheck()
    test_missing_configuration_refuses_to_construct()
    test_an_unknown_backend_name_is_refused()
    test_the_content_type_reaches_the_api()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    tail = f", {_skipped} skipped" if _skipped else ""
    print(f"RESULTS: {_passed} passed, {_failed} failed{tail}")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
