"""
Safe construction of file paths from client-supplied identifiers.
Location: backend/utils/safe_paths.py

session_store built paths as ``storage_dir / f"{session_id}.json"`` with
session_id arriving unvalidated from a WebSocket query parameter and two form
fields. Two distinct escapes, and the second is the one people miss:

    Path("data/sessions") / "../../../../tmp/evil.json"
        -> data/sessions/../../../../tmp/evil.json     (walks out)

    Path("data/sessions") / "/etc/passwd.json"
        -> /etc/passwd.json                            (base DISCARDED)

pathlib's ``/`` operator replaces the left side entirely when the right side is
absolute. That turns a join into an arbitrary path, so stripping ".." alone is
not enough.

Reachable through save_session (write) and get_session (read), so it was an
arbitrary file write and read on the service account.

Two layers, because either alone has a gap:

1. **Validate the identifier.** An allow-list of characters, bounded length.
   This is the real control -- a session id has no business containing a path
   separator, and defining what it may contain is simpler to reason about than
   enumerating what it may not.

2. **Verify containment after resolving.** Belt and braces against anything the
   pattern did not anticipate -- symlinks, platform-specific separators,
   Unicode forms that normalise into a separator. ``Path.resolve()`` collapses
   ".." and follows links, so comparing the resolved result against the
   resolved base is the check that actually holds.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# Session ids in this codebase are UUIDs or short slugs. Anything outside this
# set is not a session id, whatever else it might be.
_SAFE_ID = re.compile(r"\A[A-Za-z0-9_-]{1,128}\Z")


class UnsafeIdentifier(ValueError):
    """The identifier cannot be used to build a path."""


def validate_identifier(value: str, *, kind: str = "identifier") -> str:
    """Return `value` if it is safe to put in a filename, else raise."""
    if not value or not isinstance(value, str):
        raise UnsafeIdentifier(f"Missing {kind}.")
    if not _SAFE_ID.match(value):
        raise UnsafeIdentifier(
            f"Invalid {kind}: only letters, digits, hyphen and underscore are "
            f"allowed, up to 128 characters."
        )
    return value


def safe_path_in(base: Path, identifier: str, suffix: str = "") -> Path:
    """Build `base/identifier+suffix`, guaranteed to stay inside `base`."""
    validate_identifier(identifier, kind="session id")

    # basename() is a no-op after validation -- the allow-list already excludes
    # every separator. It is kept for two reasons: it states "only the filename
    # component is used" in a form both a reader and a static analyser
    # recognise, and it means this function is still safe if someone later
    # loosens the pattern without re-reading the rest.
    leaf = os.path.basename(f"{identifier}{suffix}")

    # realpath + commonpath rather than Path.is_relative_to. Both are correct;
    # this form is the one static analysers recognise as a containment check,
    # and an unrecognised check is indistinguishable from a missing one when
    # someone is reading a scanner report rather than the code.
    #
    # commonpath, not startswith: a prefix comparison would accept
    # "data/sessions-evil" as being inside "data/sessions".
    root = os.path.realpath(str(base))
    candidate = os.path.realpath(os.path.join(root, leaf))
    if os.path.commonpath([root, candidate]) != root:
        raise UnsafeIdentifier("Resolved path escapes its directory.")
    return Path(candidate)


def safe_dir_in(base: Path, identifier: str, *, kind: str = "identifier") -> Path:
    """Build `base/identifier` as a directory, guaranteed to stay inside `base`.

    Same reasoning as safe_path_in. Separate because a directory is created
    with mkdir(parents=True), so an unchecked traversal does not merely read or
    write in the wrong place -- it creates the wrong place first.
    """
    validate_identifier(identifier, kind=kind)
    leaf = os.path.basename(identifier)
    root = os.path.realpath(str(base))
    candidate = os.path.realpath(os.path.join(root, leaf))
    if os.path.commonpath([root, candidate]) != root:
        raise UnsafeIdentifier("Resolved path escapes its directory.")
    return Path(candidate)
