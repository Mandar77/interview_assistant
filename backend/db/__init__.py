"""
Platform persistence layer.

Provides a storage-backend-agnostic repository abstraction used by all
Phase 9+ platform services (auth, assessments, proctoring, culture, etc.).

One backend is implemented: ``json`` — file-backed collections under
``data/platform/``, zero external dependencies.

``get_repository()`` also accepts ``STORAGE_BACKEND=sql`` and tries to import
``db.sql_repository``, but that module has never been written, so the import
fails and it falls back to JSON. Setting the env var therefore does nothing
today; the hook is left in place because the fallback is harmless and the
interface is the whole point of the abstraction. Writing SqlRepository is what
would make Postgres/Supabase real.

Services depend only on :class:`Repository`; they never touch files or the DB
directly. This keeps the existing anonymous mock flow untouched while adding
multi-tenant persistence for the hiring platform.
"""

from db.repository import Repository, get_repository

__all__ = ["Repository", "get_repository"]
