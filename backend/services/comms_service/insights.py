"""
Org-level analytics over assessments, attempts and decisions.
Location: backend/services/comms_service/insights.py

The problem
-----------
Everything this product measures was readable one candidate at a time and
nowhere in aggregate. A recruiter could tell you how Dana did; nobody could
tell you how many people were invited and never started, whether the screen
is too hard, how many submissions are still waiting on a decision, or how
often the proctoring fires at all. `/progress` looks like it answers this and
does not -- it reads the candidate's own practice sessions out of their
browser's localStorage and has never had anything to do with an employer.

This module is pure. It takes rows and returns a dict; the route does the
reading and the page does the drawing. That is not tidiness for its own sake:
the interesting part here is the arithmetic and the refusals, and neither is
testable through a repository without a great deal of ceremony.

The rule every number here follows
----------------------------------
**A percentage never appears without its denominator, and absence is never
zero.** Three places where that costs something:

  * an attempt at an assessment with no proctoring switched on is NOT a clean
    attempt, so `integrity.not_monitored` is its own number and is excluded
    from the level counts rather than being filed under "none";
  * an assessment that never asked for a defence contributes nothing to the
    defence section, rather than appearing as an unanswered one;
  * there is no pass rate. Nothing in this product defines a passing score,
    and inventing a threshold here would put a fabricated metric on the most
    quotable page in the app. What a reviewer actually wants -- how many of
    the people they looked at they advanced -- is in `outcomes`, where it is
    a count of decisions somebody actually made.

What is deliberately NOT here
-----------------------------
Assistant usage. It is the one signal that cannot be read in bulk: the
interaction rows carry `attempt_id` and no `org_id`, so an org-wide figure
means one query per attempt. The candidate panel already pays that cost for
fifty rows and shows a share per candidate; paying it again for an entire
org, on a page whose whole job is to load at a glance, buys the weakest
number on it. The page says where to find it instead.
"""

from __future__ import annotations

from statistics import median as _median
from typing import Any, Dict, Iterable, List, Optional, Sequence

from services.comms_service import benchmark as bench
from services.proctoring_service import attempt_defence as defence
from services.proctoring_service.suspicion import score_integrity

#: Signals reported in the integrity breakdown, most to least telling. Fixed
#: rather than derived from the data so a quiet week does not reorder the
#: list and make two reports look like they measured different things.
SIGNAL_ORDER = [
    "multi_face_detected",
    "permission_revoked",
    "face_lost",
    "fullscreen_exit",
    "mic_muted",
    "tab_switch",
    "paste_blocked",
    "copy_blocked",
]


def _submitted(attempt: Dict[str, Any]) -> bool:
    """Whether this attempt reached the end, however it got there.

    `submitted_at` rather than the status string: an attempt closed by the
    expiry sweep is submitted and scored, and a funnel that dropped those
    would report the people most worth looking at as having never finished.
    """
    return bool(attempt.get("submitted_at")) or attempt.get("status") in (
        "submitted",
        "evaluated",
    )


def _median_of(values: Sequence[float]) -> Optional[float]:
    return round(_median(values), 1) if values else None


def build(
    *,
    assignments: Sequence[Dict[str, Any]],
    attempts: Sequence[Dict[str, Any]],
    assessments: Dict[str, Optional[Dict[str, Any]]],
    decisions: Dict[str, Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Everything the insights page shows, from rows already read.

    `assessments` is keyed by assessment id and `decisions` by attempt id,
    both possibly holding None -- a deleted assessment or an undecided
    attempt must not take the page down.
    """
    submitted = [a for a in attempts if _submitted(a)]
    decided = [
        a
        for a in attempts
        if (decisions.get(a.get("id")) or {}).get("verdict")
        and (decisions.get(a.get("id")) or {}).get("verdict") != "pending"
    ]

    return {
        "totals": {
            # The honest top-of-funnel. Counts of rows, not of people: one
            # candidate invited to three assessments is three invitations,
            # which is what a recruiter planning their week is asking about.
            "invited": len(assignments),
            "started": len(attempts),
            "submitted": len(submitted),
            "reviewed": len(decided),
            # Reported beside the funnel rather than inside it. Running out
            # of time is not a separate stage -- the work is still scored --
            # but a screen where a third of people never finish is a screen
            # with a problem in it.
            "expired": sum(1 for a in submitted if a.get("expired")),
        },
        "outcomes": _outcomes(attempts, decisions),
        "scores": _scores(attempts),
        "integrity": _integrity(attempts, assessments),
        "defence": _defence(attempts, assessments),
    }


def _outcomes(
    attempts: Sequence[Dict[str, Any]],
    decisions: Dict[str, Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """What was decided, and how much is still waiting.

    `pending` counts submitted attempts with no decision as well as ones
    explicitly left pending: from a reviewer's side those are the same
    backlog, and splitting them would make the queue look shorter than it is.
    """
    counts = {"advance": 0, "schedule_live": 0, "reject": 0, "pending": 0}
    for att in attempts:
        if not _submitted(att):
            continue
        verdict = (decisions.get(att.get("id")) or {}).get("verdict") or "pending"
        counts[verdict] = counts.get(verdict, 0) + 1
    decided = counts["advance"] + counts["schedule_live"] + counts["reject"]
    return {
        **counts,
        "decided": decided,
        # Of the people somebody actually looked at. None when nobody has
        # been looked at -- a 0% advance rate over zero decisions is a
        # sentence about nothing.
        "advance_rate": (
            round(100.0 * (counts["advance"] + counts["schedule_live"]) / decided, 1)
            if decided
            else None
        ),
    }


def _scores(attempts: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """How the cohort did, with no invented pass mark."""
    members = bench.scored(attempts)
    values = [float(a["overall_score"]) for a in members]
    return {
        "scored": len(values),
        # Attempts that finished but have no score: scoring failed, or the
        # questions were all manual. Not a zero, and not left out silently.
        "unscored": sum(1 for a in attempts if _submitted(a)) - len(values),
        "median": _median_of(values),
        "lowest": round(min(values), 1) if values else None,
        "highest": round(max(values), 1) if values else None,
        "distribution": bench.distribution(attempts),
    }


def _integrity(
    attempts: Sequence[Dict[str, Any]],
    assessments: Dict[str, Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """How often the proctoring fired, and how often it was even watching."""
    levels = {"none": 0, "low": 0, "medium": 0, "high": 0}
    not_monitored = 0
    signal_attempts: Dict[str, int] = {}

    for att in attempts:
        if not _submitted(att):
            continue
        assessment = assessments.get(att.get("assessment_id")) or {}
        result = score_integrity(
            att.get("proctoring_summary", {}), assessment.get("permissions")
        )
        if not result.assessed:
            # Nobody was watching. Filing this under "none" is the single
            # most misleading thing this page could do, and it is exactly
            # what the panel used to do before suspicion.py was written.
            not_monitored += 1
            continue
        levels[result.level] = levels.get(result.level, 0) + 1
        for signal, count in (att.get("proctoring_summary") or {}).items():
            if count:
                signal_attempts[signal] = signal_attempts.get(signal, 0) + 1

    monitored = sum(levels.values())
    return {
        "monitored": monitored,
        "not_monitored": not_monitored,
        "levels": levels,
        "flagged": levels["medium"] + levels["high"],
        # Attempts in which each signal fired at least once, not total
        # events: one restless candidate with forty tab switches should not
        # read as forty incidents. Ordered by how telling the signal is,
        # not by how often it happened.
        "signals": [
            {
                "type": signal,
                "attempts": signal_attempts[signal],
                "share": round(100.0 * signal_attempts[signal] / monitored, 1)
                if monitored
                else None,
            }
            for signal in _ordered_signals(signal_attempts)
        ],
    }


def _ordered_signals(seen: Iterable[str]) -> List[str]:
    """Known signals in their fixed order, then anything new, alphabetically."""
    seen = set(seen)
    known = [s for s in SIGNAL_ORDER if s in seen]
    return known + sorted(seen - set(SIGNAL_ORDER))


def _defence(
    attempts: Sequence[Dict[str, Any]],
    assessments: Dict[str, Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """How the one measurement about the person rather than the browser went."""
    statuses: Dict[str, int] = {}
    scores: List[float] = []
    off_code = 0
    asked = 0

    for att in attempts:
        if not _submitted(att):
            continue
        assessment = assessments.get(att.get("assessment_id")) or {}
        summary = defence.summarise(att, assessment.get("permissions"))
        if not summary["required"]:
            # The assessment never asked. Counting it as an unanswered
            # defence would turn every classic screen in the org into a
            # candidate who refused to explain themselves.
            continue
        asked += 1
        statuses[summary["status"]] = statuses.get(summary["status"], 0) + 1
        if summary["defence_score"] is not None:
            scores.append(float(summary["defence_score"]))
        if summary["grounding_concern"]:
            off_code += 1

    return {
        "asked": asked,
        "statuses": statuses,
        # Graded, not completed: a provider outage during grading leaves a
        # completed defence with no score, and averaging over the ones that
        # came back is the only honest denominator.
        "graded": len(scores),
        "median_score": _median_of(scores),
        # Explanations that did not match the submitted code. A prompt to
        # read the transcript, never a verdict -- same as everywhere else
        # this number appears.
        "off_code": off_code,
    }
