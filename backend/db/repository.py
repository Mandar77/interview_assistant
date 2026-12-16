"""
Repository - storage-backend-agnostic document store for platform data.
Location: backend/db/repository.py

A lightweight, async, collection-oriented document store. Each "collection"
(e.g. ``organizations``, ``users``, ``assessments``) holds JSON documents keyed
by an ``id`` field. This is intentionally minimal: it gives the platform
services CRUD + filtered queries without coupling them to a specific database.

Backends:
  - JsonRepository: one JSON file per collection under ``data/platform/``.
    Thread/async safe via an asyncio lock per process. This is the only
    backend that exists.
  - (not written) SqlRepository: same interface backed by Postgres. Until it
    exists, note that on a container host with an ephemeral filesystem —
    Render's free tier included — these files do not survive a restart or a
    redeploy, so platform data there is per-instance and temporary.

The public surface is deliberately small so swapping backends is trivial:
    insert, get, update, delete, find, count

Documents are plain dicts. Services own their schema (via Pydantic models)
and (de)serialize at their boundary.
"""

from __future__ import annotations

import asyncio
import time
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PLATFORM_DIR = Path("data/platform")


class Repository:
    """Abstract async document repository. See module docstring."""

    async def insert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    async def upsert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        """Write a document, replacing any existing one with the same id.

        Separate from `insert` on purpose. `insert` stays strict so a genuine
        duplicate-id bug still surfaces; this exists for the records that are
        deliberately one-per-key and replaceable.

        It exists because the two backends disagreed about what `insert` does
        to a duplicate, and only production was wrong. In memory it silently
        overwrote; against PostgREST the primary key rejected the second write
        and the caller got a 500. A recruiter changing their verdict from
        advance to reject hit exactly that, in production, while every local
        run of the same code worked.
        """
        raise NotImplementedError

    async def get(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    async def update(
        self, collection: str, doc_id: str, updates: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    async def delete(self, collection: str, doc_id: str) -> bool:
        raise NotImplementedError

    async def find(
        self,
        collection: str,
        where: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        descending: bool = True,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    async def count(
        self, collection: str, where: Optional[Dict[str, Any]] = None
    ) -> int:
        results = await self.find(collection, where=where)
        return len(results)


#: How many times to retry the rename, and how long to wait between tries.
#: Five tries over ~0.4s total: long enough to outlast a scanner or a sync
#: client holding the file, short enough that a genuinely stuck write fails
#: while someone is still watching.
_REPLACE_ATTEMPTS = 5
_REPLACE_BACKOFF_SECONDS = 0.025


def _replace_atomically(tmp: Path, path: Path) -> None:
    """Rename `tmp` over `path`, retrying the Windows-only contention case.

    `os.replace` is atomic on POSIX and on Windows, and this line used to say
    so and stop there. Atomic is not the same as always permitted: on Windows
    the rename fails with PermissionError (WinError 5) when any other process
    holds the destination open without FILE_SHARE_DELETE. Antivirus scanners
    and file-sync clients both do that, routinely and briefly -- this was
    found when a browser-test run threw it from here, on a checkout living
    inside a synced folder.

    The failure matters more than it looks. The write is already committed to
    the in-memory cache by the time this runs, so an exception here leaves the
    process believing it saved something it did not, and the JSON backend is
    the self-hosted tier's real storage rather than a test fixture.

    Retrying is the whole fix: the contention is measured in milliseconds. If
    it genuinely will not go, the error is raised rather than swallowed --
    losing a write quietly is the outcome worth avoiding, and a caller that
    sees the exception can at least say so.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                logger.error(
                    "could not replace %s after %d attempts; the write was not saved",
                    path.name, _REPLACE_ATTEMPTS,
                )
                raise
            time.sleep(_REPLACE_BACKOFF_SECONDS * (attempt + 1))


class JsonRepository(Repository):
    """File-backed repository: one JSON file per collection.

    Each file holds ``{"<id>": {document}, ...}``. An in-memory cache plus a
    per-collection asyncio lock keeps reads fast and writes consistent within
    a single process.
    """

    def __init__(self, base_dir: Optional[Path] = None):
        # Resolved at call time, not as a default argument.
        #
        # `base_dir: Path = PLATFORM_DIR` bound the module global once, at
        # import, so a test that patched repo_mod.PLATFORM_DIR to a temp
        # directory and then constructed a JsonRepository still wrote to the
        # real data/platform. test_sql_repository.py did exactly that and
        # had been seeding its fixtures into the live store for as long as
        # it has existed -- invisible, because insert() overwrote silently.
        self.base_dir = base_dir if base_dir is not None else PLATFORM_DIR
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._cache: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    def _path(self, collection: str) -> Path:
        # Guard against path traversal in collection names.
        safe = "".join(c for c in collection if c.isalnum() or c in ("_", "-"))
        return self.base_dir / f"{safe}.json"

    def _lock(self, collection: str) -> asyncio.Lock:
        if collection not in self._locks:
            self._locks[collection] = asyncio.Lock()
        return self._locks[collection]

    def _load(self, collection: str) -> Dict[str, Dict[str, Any]]:
        if collection in self._cache:
            return self._cache[collection]
        path = self._path(collection)
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:  # noqa: BLE001
                logger.error("Failed to load collection %s: %s", collection, e)
                data = {}
        else:
            data = {}
        self._cache[collection] = data
        return data

    def _flush(self, collection: str) -> None:
        path = self._path(collection)
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._cache[collection], f, indent=2, default=str)
        _replace_atomically(tmp, path)

    @staticmethod
    def _matches(doc: Dict[str, Any], where: Dict[str, Any]) -> bool:
        for key, expected in where.items():
            actual = doc.get(key)
            if isinstance(expected, (list, tuple, set)):
                if actual not in expected:
                    return False
            elif actual != expected:
                return False
        return True

    async def insert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        if "id" not in document:
            raise ValueError("Document must contain an 'id' field")
        async with self._lock(collection):
            data = self._load(collection)
            if document["id"] in data:
                # Raise, to match what the SQL backend's primary key does.
                # This used to overwrite silently, so code that double-wrote
                # a key passed every local run and returned 500 in
                # production -- which is how the recruiter verdict bug
                # survived review. Callers that mean "replace" use upsert.
                raise ValueError(
                    f"{collection}/{document['id']} already exists; use upsert() to replace it"
                )
            doc = dict(document)
            doc.setdefault("created_at", datetime.utcnow().isoformat())
            doc["updated_at"] = datetime.utcnow().isoformat()
            data[doc["id"]] = doc
            self._flush(collection)
            return doc

    async def upsert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        if "id" not in document:
            raise ValueError("Document must contain an 'id' field")
        async with self._lock(collection):
            data = self._load(collection)
            existing = data.get(document["id"]) or {}
            doc = dict(document)
            # Keep the original creation time across a replace; "created_at"
            # that moves every time the row is rewritten is not a creation
            # time.
            doc["created_at"] = existing.get("created_at") or datetime.utcnow().isoformat()
            doc["updated_at"] = datetime.utcnow().isoformat()
            data[doc["id"]] = doc
            self._flush(collection)
            return doc

    async def get(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        async with self._lock(collection):
            return self._load(collection).get(doc_id)

    async def update(
        self, collection: str, doc_id: str, updates: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        async with self._lock(collection):
            data = self._load(collection)
            existing = data.get(doc_id)
            if existing is None:
                return None
            existing.update(updates)
            existing["updated_at"] = datetime.utcnow().isoformat()
            self._flush(collection)
            return existing

    async def delete(self, collection: str, doc_id: str) -> bool:
        async with self._lock(collection):
            data = self._load(collection)
            if doc_id in data:
                del data[doc_id]
                self._flush(collection)
                return True
            return False

    async def find(
        self,
        collection: str,
        where: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        descending: bool = True,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        async with self._lock(collection):
            data = self._load(collection)
            results = [
                dict(doc)
                for doc in data.values()
                if not where or self._matches(doc, where)
            ]
        if order_by:
            results.sort(
                key=lambda d: (d.get(order_by) is None, d.get(order_by)),
                reverse=descending,
            )
        if limit is not None:
            results = results[:limit]
        return results


_repository: Optional[Repository] = None


def get_repository() -> Repository:
    """Return the process-wide repository instance (backend per env var)."""
    global _repository
    if _repository is not None:
        return _repository

    backend = os.environ.get("STORAGE_BACKEND", "json").lower()
    if backend == "sql":
        try:
            from db.sql_repository import build_from_settings  # noqa: WPS433

            _repository = build_from_settings()
            logger.info("Using SQL repository backend (Supabase/PostgREST)")
            return _repository
        except Exception as e:  # noqa: BLE001
            # Falling back is right in development, where an unconfigured
            # Supabase should not stop the app from running. In production it
            # is how a deployment silently reverts to an ephemeral disk and
            # loses data on the next redeploy, which is the failure this whole
            # module exists to end -- so there it is fatal.
            if os.environ.get("APP_ENV", "").lower() in ("production", "prod"):
                raise RuntimeError(
                    "STORAGE_BACKEND=sql was requested but the SQL backend is "
                    f"unavailable ({e}). Refusing to fall back to JSON files in "
                    "production: Render's disk is ephemeral, so that would lose "
                    "all platform data on the next redeploy without warning. "
                    "Check SUPABASE_URL and SUPABASE_KEY, and that "
                    "backend/db/schema.sql has been run."
                ) from e
            logger.warning(
                "SQL backend requested but unavailable (%s); falling back to JSON",
                e,
            )

    _repository = JsonRepository()
    logger.info("Using JSON repository backend at %s", PLATFORM_DIR)
    return _repository
