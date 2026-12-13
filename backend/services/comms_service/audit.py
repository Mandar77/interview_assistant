"""
An append-only record of who did what.
Location: backend/services/comms_service/audit.py

Why
---
`docs/EXTENSION_ROADMAP.md` lists an audit log among Phase 9's core tables and
nothing was ever written. Everything an employer does to a candidate's record
-- publishing an assessment, assigning it, advancing or rejecting somebody,
filing a review, deleting a question -- happened and left no trace beyond the
row it changed. "Who rejected this candidate, and when" had no answer, and
the one place it mattered most, the decision row, was being OVERWRITTEN in
place until scorecards landed.

Three rules
-----------
**Append only.** There is no update and no delete here, and no endpoint
offers either. A log somebody can edit is not a log; it is a document with a
suggestive name.

**Writing an entry must never fail the act it describes.** A recruiter's
rejection does not get rolled back because a logging write timed out. So
every call site wraps this and continues -- and `record` returns whether it
landed, so a caller that cares can say "this happened, and we failed to log
it" rather than pretending both halves worked.

**Identifiers, not contents.** An entry names the actor, the action and the
thing acted on. It does not carry a candidate's answers, an assessment's
questions or anybody's email. Two reasons: the log outlives the data, so an
entry holding personal data is a copy nobody prunes and a deletion request
cannot reach; and `data_rights.py` already set the precedent in its own
deletion log -- "an audit line about a deletion should not reintroduce the
identifier the deletion removed."

What `detail` may hold
----------------------
Small, bounded, non-personal facts that make an entry readable on its own: a
verdict, a count, the NAMES of fields that changed. Not their values. An
assessment update that logged its new `sections` would put the whole question
bank in the log every time somebody toggled a checkbox.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from services.proctoring_service.timing import iso, utc_now

logger = logging.getLogger(__name__)

COLLECTION = "audit_log"

#: Actions this module knows how to describe. A string outside this set is
#: still recorded -- refusing to log something because the vocabulary is
#: stale is the wrong failure -- but it will render as its raw name.
ACTIONS: Dict[str, str] = {
    "assessment.created": "created an assessment",
    "assessment.updated": "changed an assessment",
    "assessment.published": "published an assessment",
    "assessment.deleted": "deleted an assessment",
    "assessment.generated": "generated questions from a job description",
    "assessment.assigned": "assigned an assessment",
    "invite.sent": "emailed an invite",
    "decision.recorded": "recorded a decision",
    "review.filed": "filed a review",
    "bank.saved": "saved a question to the bank",
    "bank.deleted": "deleted a question from the bank",
    "template.saved": "saved a template",
}

#: Caps on what one entry may carry. The log outlives the rows it describes,
#: so an unbounded field here is an unbounded table later.
MAX_DETAIL_KEYS = 10
MAX_DETAIL_CHARS = 200
MAX_TARGET_CHARS = 128


def describe(action: str) -> str:
    """A readable phrase for an action, or the raw name when it is unknown."""
    return ACTIONS.get(action, action)


def _safe_detail(detail: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Small, bounded, non-personal. Everything else is dropped.

    Values are stringified and truncated rather than stored as given: a
    caller passing the new `sections` of an assessment would otherwise put
    the whole question set in the log on every checkbox toggle.
    """
    if not isinstance(detail, dict):
        return {}
    out: Dict[str, Any] = {}
    for key, value in list(detail.items())[:MAX_DETAIL_KEYS]:
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[str(key)[:40]] = value
        elif isinstance(value, (list, tuple)):
            # Lists are summarised to their members' names, not their
            # contents: `fields: ["permissions"]` is useful, the permissions
            # themselves are a copy of the row.
            out[str(key)[:40]] = [str(v)[:40] for v in list(value)[:MAX_DETAIL_KEYS]]
        elif value is None:
            out[str(key)[:40]] = None
        else:
            out[str(key)[:40]] = str(value)[:MAX_DETAIL_CHARS]
    return out


async def record(
    repo: Any,
    *,
    org_id: str,
    actor_id: Optional[str],
    actor_username: Optional[str],
    action: str,
    target_type: str,
    target_id: Optional[str] = None,
    detail: Optional[Dict[str, Any]] = None,
) -> bool:
    """Append one entry. Never raises; returns whether it landed.

    The return value exists so a caller can tell the difference between "this
    was logged" and "this happened and we could not log it". Nothing in the
    product currently acts on a False, which is why it is a return value and
    not an exception: the act it describes has already happened and must not
    be undone by a bookkeeping failure.
    """
    entry = {
        # Not a uuid: several entries can land in the same millisecond, and a
        # readable composite makes the row's identity obvious in a database
        # client. The timestamp carries microseconds.
        "id": f"{org_id}:{iso(utc_now())}:{action}:{target_id or '-'}",
        "org_id": org_id,
        "actor_id": actor_id,
        "actor_username": actor_username,
        "action": action,
        "target_type": target_type,
        "target_id": (str(target_id)[:MAX_TARGET_CHARS] if target_id else None),
        "detail": _safe_detail(detail),
        "at": iso(utc_now()),
    }
    try:
        await repo.insert(COLLECTION, entry)
        return True
    except Exception:  # noqa: BLE001
        # The act already happened. A failed log entry is a gap in the record
        # worth knowing about, not a reason to undo somebody's decision.
        logger.exception("Could not write an audit entry for %s", action)
        return False


def readable(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Entries with a human phrase attached, newest first.

    Sorted here rather than relying on the repository: the two backends order
    differently when a field is absent, and a log whose order depends on
    which database you are running is not a log you can read.
    """
    ordered = sorted(entries, key=lambda e: str(e.get("at") or ""), reverse=True)
    return [{**e, "description": describe(str(e.get("action") or ""))} for e in ordered]
