"""
Object storage, over Supabase Storage.
Location: backend/db/object_store.py

Why this exists
---------------
Nothing in this app has ever persisted a file. Audio uploads are read into
memory, validated, transcribed and dropped (`utils/uploads.py`). Four AWS
settings -- region, key, secret, bucket -- sat in `config/settings.py` read by
nothing, against a closed account, which made the tree look half-wired for S3
when there was no storage layer at all. They are gone; this is the real one.

Why Supabase and not R2
-----------------------
The deployment has a hard no-credit-card constraint. Cloudflare's own docs
never state whether R2's free tier needs one: "card" and "payment method"
appear on no R2 page. But enabling R2 is "Complete the checkout flow to add an
R2 subscription", and Cloudflare's billing docs say "A primary payment method
is required to purchase Cloudflare products and services". A documented
checkout is already disqualifying under that constraint, so R2 is not cleared.

Supabase is already switched on here for the database, so Storage is the same
project, the same key, and no new account. It also means `SUPABASE_URL` and
`SUPABASE_KEY` are the whole configuration story for both.

Why two implementations
-----------------------
`LocalObjectStore` is not a stub. `STORAGE_BACKEND=json` is a supported tier
(the self-hosted one), and a developer running locally should not need a
Supabase project to exercise a feature that stores a file. Both implement the
same five methods and `tests/test_object_store.py` runs the same contract
against each, so a behaviour that only one of them has is a test failure
rather than a surprise in production.

`signed_url` is the one honest asymmetry. Supabase can hand a browser a
time-limited URL that does not touch this process. A directory on local disk
cannot, so it returns None, which means "no direct URL -- stream it through
the API". Returning a fake URL would be worse: the caller would believe it.
"""

from __future__ import annotations

import logging
import posixpath
from pathlib import Path
from typing import Any, Optional, Protocol
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

#: Uploads are larger than row writes, and Render's free tier is not fast.
TIMEOUT_SECONDS = 30.0

#: Supabase caps a signed URL's lifetime well above this; the cap here is ours.
#: A link that outlives the interview it belongs to is a link that leaks it.
MAX_SIGNED_URL_SECONDS = 7 * 24 * 3600


class ObjectStoreUnavailable(RuntimeError):
    """Configuration is absent or unusable; the caller should fall back."""


class ObjectNotFound(KeyError):
    """No object at that key."""


def safe_key(key: str) -> str:
    """Normalise an object key, refusing anything that could escape the bucket.

    Keys are built from ids the server generates, but "built from" is how every
    traversal bug starts, and this is the only place that turns a key into a
    filesystem path or a URL. Rejecting here means neither implementation has
    to be the careful one.
    """
    if not key or not isinstance(key, str):
        raise ValueError("object key must be a non-empty string")
    # A colon matters on Windows and nowhere else, which is exactly why it is
    # easy to miss. posixpath.normpath knows nothing about drive letters, so
    # "C:/evil" survives normalisation unchanged -- and pathlib treats it as
    # absolute, so root / "C:/evil" DISCARDS the root and yields C:/evil.
    # The containment check in LocalObjectStore._path catches that, but a key
    # that can reach it at all means the guarantee here is platform-dependent.
    # Object keys have no business containing a colon, so refuse it outright
    # and keep the rule the same on every OS.
    if "\\" in key or "\x00" in key or ":" in key:
        raise ValueError(
            "object key may not contain backslashes, colons or NUL"
        )
    # normpath does the work: it resolves every '.' and '..' it can, so a key
    # that still begins with '..' or '/' afterwards is one that climbs above the
    # bucket root, and '.' is the empty key by another name.
    #
    # Two more branches used to sit here -- a raw startswith('/') before
    # normalising, and a scan for surviving '..' segments after. Mutation testing
    # showed neither could ever fire: normpath leaves a '..' segment only at the
    # front and preserves a leading '/', so the one condition below already
    # catches every case both of them were written for. They read as defence in
    # depth and were unreachable code, which is the thing this codebase keeps
    # having to delete.
    normalised = posixpath.normpath(key)
    if normalised.startswith("..") or normalised.startswith("/") or normalised == ".":
        raise ValueError(f"object key escapes the bucket: {key!r}")
    return normalised


class ObjectStore(Protocol):
    """What a storage backend has to do. Five methods, no more."""

    async def put(self, key: str, data: bytes, *, content_type: str = ...) -> str: ...
    async def get(self, key: str) -> bytes: ...
    async def delete(self, key: str) -> None: ...
    async def signed_url(self, key: str, *, expires_in: int = ...) -> Optional[str]: ...
    async def healthcheck(self) -> bool: ...


# ===========================================================================
# Local disk
# ===========================================================================

class LocalObjectStore:
    """Files under a directory. The self-hosted tier and local development."""

    def __init__(self, root: str) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self._root / safe_key(key)).resolve()
        # Defence in depth: safe_key already refuses traversal, but a symlink
        # inside the root could still point out of it, and that check has to
        # happen after resolution.
        if not path.is_relative_to(self._root):
            raise ValueError(f"object key escapes the store root: {key!r}")
        return path

    async def put(self, key: str, data: bytes,
                  *, content_type: str = "application/octet-stream") -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return safe_key(key)

    async def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise ObjectNotFound(key) from None

    async def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    async def signed_url(self, key: str, *, expires_in: int = 3600) -> Optional[str]:
        """None: a directory cannot hand out a URL. Stream it through the API."""
        return None

    async def healthcheck(self) -> bool:
        probe = self._root / ".__probe__"
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            probe.write_bytes(b"ok")
            ok = probe.read_bytes() == b"ok"
            probe.unlink(missing_ok=True)
            return ok
        except OSError:
            return False


# ===========================================================================
# Supabase Storage
# ===========================================================================

class SupabaseObjectStore:
    """Supabase Storage over its REST API, with httpx -- already a dependency.

    Same reasoning as `db/sql_repository.py`: no extra SDK, no connection pool,
    and nothing that minds the instance going to sleep.
    """

    def __init__(self, url: str, key: str, bucket: str, transport: Any = None) -> None:
        if not url or not key:
            raise ObjectStoreUnavailable(
                "SUPABASE_URL and SUPABASE_KEY must both be set for "
                "OBJECT_STORE_BACKEND=supabase"
            )
        if not bucket:
            raise ObjectStoreUnavailable("OBJECT_STORE_BUCKET must be set")
        self._base = url.rstrip("/") + "/storage/v1"
        self._bucket = bucket
        # Only the tests pass this. Without the seam the only way to exercise
        # this class is against a live project, so it would ship untested.
        self._transport = transport
        self._auth = {"apikey": key, "Authorization": f"Bearer {key}"}

    def _object_url(self, key: str) -> str:
        # safe_key first, then percent-encode. quote() alone would happily
        # encode '..' into '..' and pass it straight through.
        return f"{self._base}/object/{quote(self._bucket, safe='')}/{quote(safe_key(key))}"

    async def _request(self, method: str, url: str, *,
                       headers: Optional[dict] = None, **kwargs: Any) -> httpx.Response:
        # Merge rather than replace: every request needs the auth pair, and a
        # caller adding Content-Type must not drop it.
        merged = {**self._auth, **(headers or {})}
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=self._transport
        ) as client:
            return await client.request(method, url, headers=merged, **kwargs)

    async def put(self, key: str, data: bytes,
                  *, content_type: str = "application/octet-stream") -> str:
        resp = await self._request(
            "POST", self._object_url(key), content=data,
            # Without x-upsert a second write to the same key is a 409. Keys
            # here are derived from ids, so a retried upload must not fail.
            headers={"Content-Type": content_type, "x-upsert": "true"},
        )
        if resp.status_code >= 400:
            # The body can echo the object path, which encodes who this is
            # about. Log the status and the operation, never the payload.
            logger.error("supabase storage put failed",
                         extra={"status": resp.status_code})
            raise RuntimeError(f"Supabase storage PUT returned {resp.status_code}")
        return safe_key(key)

    async def get(self, key: str) -> bytes:
        resp = await self._request("GET", self._object_url(key))
        if resp.status_code in (400, 404):
            raise ObjectNotFound(key)
        if resp.status_code >= 400:
            logger.error("supabase storage get failed",
                         extra={"status": resp.status_code})
            raise RuntimeError(f"Supabase storage GET returned {resp.status_code}")
        return resp.content

    async def delete(self, key: str) -> None:
        resp = await self._request("DELETE", self._object_url(key))
        # Deleting something that is not there is not an error. Retention
        # sweeps re-run, and a second pass must not blow up.
        if resp.status_code in (400, 404):
            return
        if resp.status_code >= 400:
            logger.error("supabase storage delete failed",
                         extra={"status": resp.status_code})
            raise RuntimeError(f"Supabase storage DELETE returned {resp.status_code}")

    async def signed_url(self, key: str, *, expires_in: int = 3600) -> Optional[str]:
        """A time-limited URL the browser fetches directly.

        This is the reason to have object storage at all on this tier: a
        recording streamed through the API would be served by a 512 MB
        instance that is also running the interview.
        """
        expires_in = max(1, min(int(expires_in), MAX_SIGNED_URL_SECONDS))
        resp = await self._request(
            "POST",
            f"{self._base}/object/sign/{quote(self._bucket, safe='')}/{quote(safe_key(key))}",
            json={"expiresIn": expires_in},
        )
        if resp.status_code in (400, 404):
            raise ObjectNotFound(key)
        if resp.status_code >= 400:
            logger.error("supabase storage sign failed",
                         extra={"status": resp.status_code})
            raise RuntimeError(f"Supabase storage sign returned {resp.status_code}")
        signed = (resp.json() or {}).get("signedURL")
        if not signed:
            raise RuntimeError("Supabase storage sign returned no URL")
        # The API returns a path, not an absolute URL. Handing that to a
        # browser as-is produces a request to the frontend's own origin.
        return f"{self._base}{signed}" if signed.startswith("/") else signed

    async def healthcheck(self) -> bool:
        """Does the bucket exist and does this key reach it?

        Distinguishes the two silent misconfigurations: a key that is not the
        service_role key authenticates and sees nothing, and a bucket that was
        never created looks identical to an empty one on every other call.
        """
        try:
            resp = await self._request(
                "GET", f"{self._base}/bucket/{quote(self._bucket, safe='')}"
            )
            return resp.status_code == 200
        except Exception:  # noqa: BLE001
            return False


# ===========================================================================
# Selection
# ===========================================================================

def build_from_settings() -> ObjectStore:
    """Construct the configured store.

    Raises ObjectStoreUnavailable when `supabase` is asked for and cannot be
    built, rather than falling back to local disk. A silent fallback here is
    how `STORAGE_BACKEND=sql` quietly wrote to an ephemeral disk for weeks.
    """
    from config.settings import settings

    backend = (settings.object_store_backend or "local").strip().lower()
    if backend == "supabase":
        return SupabaseObjectStore(
            settings.supabase_url or "",
            settings.supabase_key or "",
            settings.object_store_bucket,
        )
    if backend != "local":
        raise ObjectStoreUnavailable(
            f"OBJECT_STORE_BACKEND must be 'local' or 'supabase', not {backend!r}"
        )
    return LocalObjectStore(settings.object_store_dir)


__all__ = [
    "ObjectStore",
    "LocalObjectStore",
    "SupabaseObjectStore",
    "ObjectStoreUnavailable",
    "ObjectNotFound",
    "build_from_settings",
    "safe_key",
    "MAX_SIGNED_URL_SECONDS",
]
