"""
Postgres-backed repository, over Supabase.
Location: backend/db/sql_repository.py

This module is why `STORAGE_BACKEND=sql` did nothing. `get_repository()` has
always tried to import it and always fallen back to JSON files, because it was
never written. On Render's free tier those files sit on an ephemeral disk, so
every redeploy silently erased every account, assessment and attempt. The
`SUPABASE_URL` and `SUPABASE_KEY` variables were set and inert.

**Why PostgREST over a Postgres driver.** Supabase exposes PostgREST at
`${SUPABASE_URL}/rest/v1`, which is reachable with `httpx` -- already a
dependency. The alternative, SQLAlchemy + asyncpg, is three dependencies and a
connection pool, and Render's free tier sleeps the instance, so pooled
connections to a sleeping app are their own problem. HTTP has none of that.

**Why one table and not one per collection.** The interface this implements is
a document store: arbitrary dicts, no fixed schema, queried by equality on
whatever fields a caller happens to pass. A table per collection would mean a
migration every time a service adds a field, to get back exactly the behaviour
`jsonb` already provides. See `db/schema.sql`.

**What this does not do.** No transactions across documents, because the
interface has no concept of one and nothing in the app needs it. No joins --
callers already query one collection at a time. If either becomes necessary,
that is the point to reach for a real driver rather than to extend this.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

TABLE = "documents"
TIMEOUT_SECONDS = 10.0


class SqlRepositoryUnavailable(RuntimeError):
    """Configuration is absent or unusable; the caller should fall back."""


def _encode(value: Any) -> str:
    """Render a Python value as a PostgREST filter operand.

    PostgREST compares `jsonb ->> key` as text, so everything has to be text
    and it has to match how Postgres renders that type. Python's `True` is not
    Postgres's `true`, and `None` is not `null` -- getting either wrong turns a
    filter into one that silently matches nothing.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class SqlRepository:
    """Document store backed by a single `documents` table.

    Shares no code with `JsonRepository` but must behave identically: the
    services depend on `Repository`, not on either implementation.
    """

    def __init__(self, url: str, key: str, transport: Any = None) -> None:
        if not url or not key:
            raise SqlRepositoryUnavailable(
                "SUPABASE_URL and SUPABASE_KEY must both be set for STORAGE_BACKEND=sql"
            )
        self._base = url.rstrip("/") + "/rest/v1"
        # Only the tests pass this. Without the seam, the only way to exercise
        # this class is against a live Supabase project, which means it would
        # ship untested -- and the bug it exists to fix is silent data loss.
        # tests/test_sql_repository.py drives it through an in-memory PostgREST.
        self._transport = transport
        self._headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            # Without this, writes return an empty body and callers that expect
            # the stored row back get None.
            "Prefer": "return=representation",
        }

    # ---- plumbing --------------------------------------------------------

    async def _request(
        self,
        method: str,
        params: str = "",
        json_body: Any = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        """Issue one PostgREST request.

        CodeQL reports `py/partial-ssrf` (critical) on the `client.request`
        below, and has done repeatedly -- it re-fires whenever a new caller
        adds another path from request data to a filter value, which is how
        PR #58, #65 and #67 each managed to "introduce" the same finding in
        code none of them touched.

        It is a false positive, and "partial" is the whole of the answer. The
        scheme, host and path come from `self._base`, built once from
        SUPABASE_URL in settings and never from a request. Only the query
        string varies, and every value interpolated into it goes through
        `quote(..., safe="")` in `_filters()` -- which escapes `/ ? & # :` as
        well as the obvious characters, so a crafted value cannot break out of
        its own parameter, let alone retarget the request at another host.

        **Do not add a `# codeql[py/partial-ssrf]` comment here.** GitHub's
        documentation describes no inline suppression mechanism, and under the
        standard `codeql-action/analyze` setup such comments are inert: the
        alert appears anyway and the comment quietly reads as a control that
        is doing something. Dismissing the alert is the documented route, it
        applies to every branch, and alert #84 is dismissed as a false
        positive with this reasoning attached.

        A repo-wide `query-filters: exclude` was considered and rejected. The
        filter takes a query id with no path qualifier, so it would also
        switch off partial-SSRF detection in `culture_service/crawler.py`,
        which fetches URLs a user supplies and is the one place in this
        codebase where the finding would be real.
        """
        url = f"{self._base}/{TABLE}"
        if params:
            url += f"?{params}"
        headers = {**self._headers, **(extra_headers or {})}
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=self._transport
        ) as client:
            resp = await client.request(method, url, headers=headers, json=json_body)
        if resp.status_code >= 400:
            # The response body can echo the row, which may hold personal data.
            # Log the status and the operation, never the payload.
            logger.error(
                "supabase %s failed", method, extra={"status": resp.status_code}
            )
            raise RuntimeError(f"Supabase {method} returned {resp.status_code}")
        if resp.status_code == 204 or not resp.content:
            return []
        return resp.json()

    @staticmethod
    def _filters(collection: str, where: Optional[Dict[str, Any]]) -> str:
        parts = [f"collection=eq.{quote(collection, safe='')}"]
        for field, value in (where or {}).items():
            if field == "id":
                parts.append(f"id=eq.{quote(_encode(value), safe='')}")
            elif value is None:
                # `doc->>field` is SQL NULL both when the key is absent and
                # when its value is JSON null, so `is.null` covers the case the
                # callers actually mean: "no value here".
                parts.append(f"doc->>{quote(field, safe='')}=is.null")
            else:
                parts.append(
                    f"doc->>{quote(field, safe='')}=eq.{quote(_encode(value), safe='')}"
                )
        return "&".join(parts)

    # ---- Repository interface -------------------------------------------

    async def insert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = document.get("id")
        if not doc_id:
            raise ValueError("document must carry an 'id'")
        await self._request(
            "POST",
            json_body={"collection": collection, "id": str(doc_id), "doc": document},
        )
        return document

    async def upsert(self, collection: str, document: Dict[str, Any]) -> Dict[str, Any]:
        """Insert, or replace a row with the same (collection, id).

        PostgREST needs `resolution=merge-duplicates` to turn a POST into an
        upsert; without it the primary key rejects the second write with a
        409 and the caller sees a 500. That is not set on the shared header
        on purpose -- making every insert an upsert would hide genuine
        duplicate-id bugs -- so it is added here, for the one operation that
        means it.
        """
        doc_id = document.get("id")
        if not doc_id:
            raise ValueError("document must carry an 'id'")
        await self._request(
            "POST",
            json_body={"collection": collection, "id": str(doc_id), "doc": document},
            extra_headers={"Prefer": "return=representation,resolution=merge-duplicates"},
        )
        return document

    async def get(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        rows = await self._request(
            "GET",
            params=f"{self._filters(collection, {'id': doc_id})}&select=doc&limit=1",
        )
        return rows[0]["doc"] if rows else None

    async def update(
        self, collection: str, doc_id: str, updates: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        current = await self.get(collection, doc_id)
        if current is None:
            return None
        merged = {**current, **updates}
        # Read-modify-write, exactly as JsonRepository does. Two concurrent
        # updates to the same document can lose one; the services update
        # documents they own from a single request, so the window does not
        # arise in practice. A jsonb merge server-side would close it if that
        # ever changes.
        await self._request(
            "PATCH",
            params=self._filters(collection, {"id": doc_id}),
            json_body={"doc": merged},
        )
        return merged

    async def delete(self, collection: str, doc_id: str) -> bool:
        rows = await self._request(
            "DELETE", params=self._filters(collection, {"id": doc_id})
        )
        return bool(rows)

    async def find(
        self,
        collection: str,
        where: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        descending: bool = True,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        params = f"{self._filters(collection, where)}&select=doc"
        if order_by:
            direction = "desc" if descending else "asc"
            # nullslast keeps rows missing the sort key from leading the list,
            # which is what Postgres does by default for DESC and not for ASC.
            params += f"&order=doc->>{quote(order_by, safe='')}.{direction}.nullslast"
        if limit:
            params += f"&limit={int(limit)}"
        rows = await self._request("GET", params=params)
        return [r["doc"] for r in rows]

    async def count(
        self, collection: str, where: Optional[Dict[str, Any]] = None
    ) -> int:
        return len(await self.find(collection, where=where))

    async def healthcheck(self) -> bool:
        """Cheap round trip, used by readiness rather than by request paths."""
        try:
            await self._request("GET", params="select=id&limit=1")
            return True
        except Exception:  # noqa: BLE001
            return False


def build_from_settings() -> SqlRepository:
    """Construct from settings, raising SqlRepositoryUnavailable if unusable."""
    from config.settings import settings

    return SqlRepository(settings.supabase_url or "", settings.supabase_key or "")


__all__ = ["SqlRepository", "SqlRepositoryUnavailable", "build_from_settings", "TABLE"]
