"""
What the reviewer sees about assistant use on one attempt.
Location: backend/services/assist_service/summary.py

The recruiter panel already answers "was anything suspicious" with a weighted
integrity read. This answers a different and, in 2026, more useful question:
how much of what was submitted did the candidate write?

The distinction this module exists to preserve
----------------------------------------------
Three states that a single percentage would collapse into one, and that lead
a reviewer to opposite conclusions:

* **not available** -- this assessment did not offer an assistant, or the
  attempt predates it. There is no record because nobody was recording.
* **available, not used** -- the assistant was there and the candidate did
  not touch it. They wrote it themselves, and that is a finding.
* **used** -- here is how much, and which lines.

Reporting 0% for the first case would claim the candidate wrote everything
unaided on evidence that was never collected. That is the same mistake the
integrity column used to make by showing "Clean" for attempts nobody was
watching, and it is worth not making twice.

The share itself is deliberately a crude measure; see attribution.py for what
it cannot tell you. It is a conversation starter, and the thing that turns it
into a judgement is the grounded defence grader, which scores whether the
candidate can account for the code whoever wrote it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from services.assist_service.attribution import attribute

#: Share above which the panel calls attention to it. Not a threshold for
#: wrongdoing -- using an agent is permitted -- but the point past which "how
#: much of this is theirs" is worth a reviewer's minute.
NOTABLE_SHARE = 0.5


def _coding_answers(attempt: dict) -> List[dict]:
    """Submitted answers that actually contain code."""
    return [
        a
        for a in (attempt.get("answers") or [])
        if isinstance(a, dict) and (a.get("code") or "").strip()
    ]


def summarise_attempt(
    attempt: dict,
    interactions: List[dict],
    *,
    assistant_offered: Optional[bool] = None,
) -> Dict[str, Any]:
    """Assistant usage and code attribution for one attempt.

    `assistant_offered` lets the caller say explicitly whether the feature
    was available. When it is None the presence of any logged turn is taken
    as proof that it was -- which is right for attempts recorded before the
    assessment carried the flag, and conservative for the rest: an attempt
    with no turns and no flag reports "not available" rather than claiming
    the candidate declined help nobody offered them.
    """
    turns = sorted(
        (t for t in interactions if isinstance(t, dict)),
        key=lambda t: t.get("turn") or 0,
    )

    offered = bool(turns) if assistant_offered is None else bool(assistant_offered)

    if not offered:
        return {
            "available": False,
            "used": False,
            "total_turns": 0,
            "by_mode": {},
            "redactions": 0,
            "per_question": [],
            "overall_agent_share": None,
            "notable": False,
        }

    by_mode: Dict[str, int] = {}
    redactions = 0
    for t in turns:
        mode = t.get("mode") or "ask"
        by_mode[mode] = by_mode.get(mode, 0) + 1
        redactions += int(t.get("redactions") or 0)

    agent_turns = [t for t in turns if t.get("mode") == "agent"]

    per_question: List[Dict[str, Any]] = []
    total_submitted = 0
    total_matched = 0

    for answer in _coding_answers(attempt):
        question_id = answer.get("question_id")
        # Agent turns are matched to the question they were asked on. A turn
        # with no question_id (an older client, or a general question) counts
        # towards every question rather than none: excluding it would let
        # anyone evade attribution by asking without the editor focused.
        relevant = [
            t.get("reply", "")
            for t in agent_turns
            if t.get("question_id") in (question_id, None)
        ]
        result = attribute(answer.get("code") or "", relevant)
        per_question.append({"question_id": question_id, **result.to_dict()})
        total_submitted += result.submitted_lines
        total_matched += result.matched_lines

    overall = (total_matched / total_submitted) if total_submitted else None

    return {
        "available": True,
        "used": bool(turns),
        "total_turns": len(turns),
        "by_mode": by_mode,
        # Redactions happened in a mode that refuses to write code, so they
        # are attempts that failed. Worth seeing, not worth accusing over.
        "redactions": redactions,
        "per_question": per_question,
        "overall_agent_share": None if overall is None else round(overall, 3),
        "notable": overall is not None and overall >= NOTABLE_SHARE,
    }
