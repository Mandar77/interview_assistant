"""
Structured reviews: several opinions on one candidate, kept apart.
Location: backend/services/comms_service/scorecards.py

The defect this exists to fix
-----------------------------
A decision row's id IS the attempt id, and it is upserted. So two reviewers
looking at the same candidate silently overwrote each other: the second
verdict replaced the first, `decided_by` was replaced with it, and nothing
anywhere recorded that a first opinion had existed. The panel showed one
verdict and gave a reader no way to tell whether one person had decided or
three had argued.

The final decision stays singular, because a hiring decision is singular.
What was missing is everything underneath it.

Independence, enforced rather than requested
--------------------------------------------
A reviewer cannot read anybody else's review until they have submitted their
own. This is the whole reason panel interviews use separate scorecards:
reading "strong hire" before you write yours moves what you write, reliably
and without anyone noticing. Asking people not to look does not work, so the
endpoint does not serve it -- a reviewer who has not submitted sees how many
others have, and nothing else.

Why four points and no middle
-----------------------------
1 strong no, 2 no, 3 yes, 4 strong yes. An even scale has no "fine either
way", which is the rating people reach for when they have not decided, and
which tells whoever reads the scorecard nothing. This is the convention
Greenhouse and most structured-interview practice use, for that reason.

Three refusals
--------------
**One review is not a consensus.** A single review reports `single`, never
`unanimous`. Agreement between one person and nobody is not agreement.

**Verdicts are never averaged.** Two advances and a reject is reported as
two advances and a reject. A mean of three verdicts is a number that is
highest exactly when the disagreement matters most.

**An unrated criterion is unrated.** Not a 2.5, not dropped silently. The
summary reports how many reviewers rated each one, so a criterion two people
skipped cannot read as agreement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

#: What a reviewer scores when the assessment names nothing of its own.
#: Deliberately few and deliberately generic: a long rubric gets filled in
#: down the middle, and a rubric nobody can answer gets skipped.
DEFAULT_CRITERIA: List[str] = [
    "Problem solving",
    "Code quality",
    "Communication",
    "Role fit",
]

#: The scale, and what each point means when a reader sees the number later.
RATING_LABELS: Dict[int, str] = {
    1: "Strong no",
    2: "No",
    3: "Yes",
    4: "Strong yes",
}

MIN_RATING = 1
MAX_RATING = 4

#: Verdicts a review may carry. `pending` is not among them: a review with no
#: opinion in it is not a review, and letting one be filed would put a row in
#: the count that says nothing.
REVIEW_VERDICTS = ("advance", "schedule_live", "reject")

#: Verdicts that mean "keep going". Used only to tell a real disagreement
#: from two people who agree on the direction and differ on the next step.
FORWARD_VERDICTS = ("advance", "schedule_live")

MAX_NOTE_CHARS = 4000


def criteria_for(assessment: Optional[Dict[str, Any]]) -> List[str]:
    """What this assessment's scorecard asks about.

    An assessment may name its own; most will not, and the defaults are a
    better starting point than an empty scorecard that makes every reviewer
    invent their own axes and then compare incomparable numbers.
    """
    named = (assessment or {}).get("scorecard_criteria")
    if isinstance(named, list):
        cleaned = [str(c).strip() for c in named if str(c).strip()]
        if cleaned:
            return cleaned
    return list(DEFAULT_CRITERIA)


def clean_ratings(raw: Optional[Dict[str, Any]], criteria: Sequence[str]) -> Dict[str, int]:
    """Ratings for criteria this scorecard actually has, in range.

    Anything else is dropped rather than stored: a rating against a criterion
    the assessment does not ask about cannot be rendered beside anybody
    else's, and a 9 on a four-point scale is a client bug, not an opinion.
    """
    allowed = set(criteria)
    out: Dict[str, int] = {}
    for name, value in (raw or {}).items():
        if name not in allowed:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if MIN_RATING <= value <= MAX_RATING:
            out[name] = value
    return out


@dataclass(frozen=True)
class CriterionSpread:
    """What reviewers said about one criterion, without flattening it."""

    name: str
    #: Every rating given, sorted. Not a mean: a 1 and a 4 average to the
    #: same 2.5 as two 2s and a 3, and those are opposite situations.
    ratings: List[int] = field(default_factory=list)
    #: Reviewers who left this one blank. Shown, because a criterion two
    #: people skipped must not read as agreement between the rest.
    unrated: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ratings": self.ratings,
            "unrated": self.unrated,
            "low": min(self.ratings) if self.ratings else None,
            "high": max(self.ratings) if self.ratings else None,
            # True when reviewers landed on opposite sides of the scale.
            # The four-point scale has no middle, so this is unambiguous.
            "disputed": bool(self.ratings)
            and min(self.ratings) <= 2
            and max(self.ratings) >= 3,
        }


def summarise(reviews: Sequence[Dict[str, Any]], criteria: Sequence[str]) -> Dict[str, Any]:
    """The panel's reading of every review on one attempt."""
    verdicts: Dict[str, int] = {}
    for review in reviews:
        verdict = review.get("verdict")
        if verdict in REVIEW_VERDICTS:
            verdicts[verdict] = verdicts.get(verdict, 0) + 1

    spreads = []
    for name in criteria:
        ratings = sorted(
            r["ratings"][name]
            for r in reviews
            if isinstance(r.get("ratings"), dict) and name in r["ratings"]
        )
        spreads.append(
            CriterionSpread(name=name, ratings=ratings, unrated=len(reviews) - len(ratings))
        )

    return {
        "count": len(reviews),
        "verdicts": verdicts,
        "agreement": _agreement(verdicts),
        "criteria": [s.to_dict() for s in spreads],
    }


def _agreement(verdicts: Dict[str, int]) -> str:
    """none | single | unanimous | leaning | split.

    `single` exists so a lone review can never be rendered as agreement.
    `leaning` is two people who both want to go forward and differ on whether
    the next step is an offer stage or another interview -- a real difference,
    but not the one a reviewer opening this panel is worried about.
    """
    total = sum(verdicts.values())
    if total == 0:
        return "none"
    if total == 1:
        return "single"
    if len(verdicts) == 1:
        return "unanimous"
    forward = sum(v for k, v in verdicts.items() if k in FORWARD_VERDICTS)
    return "leaning" if forward in (0, total) else "split"


def visible_to(
    reviews: Sequence[Dict[str, Any]], reviewer_id: Optional[str]
) -> Dict[str, Any]:
    """What this reviewer is allowed to see, and why they cannot see more.

    Everything else in this module is arithmetic. This is the part that
    carries the design: until you have filed your own review, the others are
    a number. Reading somebody else's "strong hire" first changes what you
    write, every time, and nobody who does it notices that it did.
    """
    mine = next((r for r in reviews if r.get("reviewer_id") == reviewer_id), None)
    others = [r for r in reviews if r.get("reviewer_id") != reviewer_id]
    return {
        "mine": mine,
        "others": others if mine else [],
        # Always honest about how many exist, even while they are withheld:
        # "nobody else has looked at this" and "two people have and you
        # cannot see them yet" are different things to be told.
        "others_count": len(others),
        "withheld": bool(others) and mine is None,
    }
