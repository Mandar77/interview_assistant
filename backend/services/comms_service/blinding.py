"""
Blind review: judge the work before you know whose it is.
Location: backend/services/comms_service/blinding.py

Why
---
A name carries a gender, an ethnicity, a university and sometimes an age, and
all four move a reviewer's reading of the same submission. This is the oldest
and best-evidenced finding in hiring research, and every structured-interview
product sells some version of it. The panel showed the username at the top of
every row.

One rule, two effects
---------------------
A candidate's name is hidden until THIS reviewer has filed their own review
of that attempt. That is the same rule the scorecard already enforces for
reading other people's reviews, and it is deliberately the same rule rather
than a second one: you form your own judgement first, then you see who it was
and what everybody else thought.

So there is no "reveal" button and no escape hatch to audit, because the
escape hatch is the thing the reviewer was going to do anyway. A toggle would
be worse than nothing -- it would let a reviewer look, feel they had chosen
not to be influenced, and be influenced.

Server-side, because a mask is not a mask
-----------------------------------------
The name is replaced in the response, not hidden in the client. A client-side
blur is defeated by devtools and, worse, gives an honest reviewer confidence
in a protection that is not there. Everything else in this codebase that
withholds something withholds it at the endpoint; this is the same.

The pseudonym
-------------
Derived from the attempt id, so it is stable: two reviewers talking about
"Candidate 7A3F2B" mean the same person, a reload does not rename everybody,
and the name does not shuffle when a new candidate submits. Six hex digits --
16.7 million -- so a collision inside one assessment is not a thing that
happens, and short enough to say out loud.

What this does NOT hide
-----------------------
The work itself. A candidate who writes their name in a comment, or says it
in a spoken defence answer, has identified themselves, and no amount of
redaction at this layer changes that. Claiming otherwise would be the usual
mistake: a privacy control that is sold as complete and is not.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional, Sequence

#: Hex digits of the attempt-id digest in a pseudonym. Six is 16.7 million,
#: which makes a collision within one assessment a non-event, and is still
#: short enough for two people to say to each other.
PSEUDONYM_DIGITS = 6


def blind_required(assessment: Optional[Dict[str, Any]]) -> bool:
    """Whether this assessment is reviewed blind."""
    return bool((assessment or {}).get("blind_review"))


def pseudonym(attempt_id: Optional[str]) -> str:
    """A stable stand-in name for one attempt.

    From the attempt id rather than a counter: a counter would renumber
    everybody the moment the panel is sorted differently or somebody new
    submits, and a reviewer who wrote "Candidate 3 was strong" in their notes
    would be wrong by the afternoon.
    """
    if not attempt_id:
        # Not a crash, and not a shared name either -- an attempt with no id
        # is a bug upstream, and giving it the same pseudonym as every other
        # broken row would make two different people look like one.
        return "Candidate ?"
    digest = hashlib.sha256(str(attempt_id).encode("utf-8")).hexdigest()
    return f"Candidate {digest[:PSEUDONYM_DIGITS].upper()}"


def apply_to_row(
    row: Dict[str, Any],
    *,
    blind: bool,
    reviewed: bool,
) -> Dict[str, Any]:
    """One panel row, with the name replaced when it should be.

    `blinded` rides along so the panel can say WHY a row has no name on it.
    A pseudonym with no explanation reads as a bug, or worse as a candidate
    who declined to give their name.
    """
    if not blind or reviewed:
        return {**row, "blinded": False}
    return {
        **row,
        "candidate_username": pseudonym(row.get("attempt_id") or row.get("id")),
        "blinded": True,
    }


def reviewed_by(reviews: Sequence[Dict[str, Any]], reviewer_id: Optional[str]) -> bool:
    """Whether this reviewer has already filed on this attempt.

    The one thing that lifts the blind, and the same condition the scorecard
    uses to release other people's reviews.
    """
    return any(r.get("reviewer_id") == reviewer_id for r in reviews)
