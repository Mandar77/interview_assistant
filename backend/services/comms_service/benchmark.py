"""
Where one attempt sits among everyone who took the same assessment.
Location: backend/services/comms_service/benchmark.py

The problem
-----------
The panel shows "72". A recruiter reading it has no way to know whether 72 is
the best submission they have received or the worst, because an assessment's
scale is set by its own questions: a hard screen where nobody clears 60 and a
gentle one where everybody clears 80 both produce numbers in the same column,
styled identically. Every competitor leads with cohort ranking for exactly
this reason -- a raw score is a measurement without a unit.

Nothing here is new data. It is the scores already on the attempts, read
against each other instead of one at a time.

What counts as the cohort
-------------------------
Scored attempts at the SAME assessment, in the same org. Not "every attempt",
because an attempt still in progress has no score and counting it as a zero
would push everybody else up a few points for the crime of being early. Not
across assessments, for the same reason the similarity comparison refuses to:
ranking an answer to one problem against an answer to a different one is
arithmetic, not information.

The percentile, and why it is never 0 or 100
--------------------------------------------
`100 * (below + equal / 2) / n` -- the mid-rank convention. Two properties
earn it its place over the commoner "percent at or below":

  * nobody in their own cohort gets 100th percentile. You cannot outrank
    yourself, and a reviewer shown "100th" will read it as "beat everyone",
    which is not what being top of three people means;
  * ties share a position instead of being ordered by whichever row the
    database returned first. Two candidates who scored 71 get the same
    number, every time, in any order.

Honesty about thin cohorts
--------------------------
A percentile over three people is a true statement about three people and
almost nothing about the candidate. It is reported with `cohort_size` always
and `thin` below MEANINGFUL_COHORT, so the panel can show the denominator
rather than a bare "67th percentile" that invites a reader to imagine a
cohort of hundreds.

And a cohort of one is not a cohort. `compared: false` with no percentile,
the same way `compared` works for similarity -- because "nobody to compare
against" and "compared, and they are average" are different answers, and a
column that renders both as a dash tells a reviewer neither.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median as _median
from typing import Any, Dict, List, Optional, Sequence

#: Below this, a percentile is reported but marked thin. Five is the point at
#: which each person stops being worth twenty-odd percentile points on their
#: own; it is a judgement, not a result, and it is here rather than inline so
#: the panel and the tests agree on one number.
MEANINGFUL_COHORT = 5


@dataclass(frozen=True)
class CohortStanding:
    """One attempt's position among its cohort, with the cohort attached."""

    #: False when there was nothing to compare against. Not the same as average.
    compared: bool
    #: Scored attempts in the comparison, including this one. 0 when uncompared.
    cohort_size: int
    percentile: Optional[float] = None
    #: 1-based, ties share the better position. 3 of 10, not "3rd".
    rank: Optional[int] = None
    #: The cohort's middle score, so a percentile has something to sit beside.
    median: Optional[float] = None
    #: True when the cohort is too small for the percentile to carry much.
    thin: bool = False

    def to_dict(self) -> dict:
        return {
            "compared": self.compared,
            "cohort_size": self.cohort_size,
            "percentile": self.percentile,
            "rank": self.rank,
            "median": self.median,
            "thin": self.thin,
        }


#: What an attempt with no standing reports. A constant rather than a literal
#: in three places, so "uncompared" has exactly one shape on the wire.
NOT_COMPARED = CohortStanding(compared=False, cohort_size=0)


def scored(attempts: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The attempts that have a score to be ranked by.

    An attempt in progress has `overall_score: None`, and so does one whose
    scoring failed. Neither is a zero, and treating them as one would lift
    every real submission's percentile for free.
    """
    return [
        a
        for a in attempts
        if isinstance(a.get("overall_score"), (int, float))
        and not isinstance(a.get("overall_score"), bool)
    ]


class Cohort:
    """Everyone scored on one assessment, ready to be asked about any of them.

    Built once per panel render rather than per row: the arithmetic is
    trivial, but re-filtering fifty attempts fifty times to answer fifty
    questions about the same list is the kind of thing that is invisible at
    ten rows and embarrassing at five hundred.
    """

    def __init__(self, attempts: Sequence[Dict[str, Any]]):
        members = scored(attempts)
        self._scores = sorted(float(a["overall_score"]) for a in members)
        self._by_id = {a["id"]: float(a["overall_score"]) for a in members if a.get("id")}
        self.size = len(self._scores)
        self.median = round(_median(self._scores), 1) if self._scores else None

    def standing_for_score(self, score: Optional[float]) -> CohortStanding:
        """Where this score sits. `NOT_COMPARED` when the question is empty."""
        # One person is not a cohort, and an unscored attempt has no position
        # in one. Both are "we did not compare", which the panel renders
        # differently from a middling result.
        if score is None or self.size < 2:
            return NOT_COMPARED

        below = sum(1 for s in self._scores if s < score)
        equal = sum(1 for s in self._scores if s == score)
        above = self.size - below - equal

        return CohortStanding(
            compared=True,
            cohort_size=self.size,
            percentile=round(100.0 * (below + equal / 2) / self.size, 1),
            rank=above + 1,
            median=self.median,
            thin=self.size < MEANINGFUL_COHORT,
        )

    def standing(self, attempt: Dict[str, Any]) -> CohortStanding:
        """Where this attempt sits among its own cohort.

        Read through the attempt's id where possible so that an attempt which
        is NOT in the cohort -- a different assessment, another org, one still
        in progress -- cannot borrow a position from a score that happens to
        match.
        """
        attempt_id = attempt.get("id")
        if attempt_id is not None and attempt_id not in self._by_id:
            return NOT_COMPARED
        raw = attempt.get("overall_score")
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            return NOT_COMPARED
        return self.standing_for_score(float(raw))


def distribution(attempts: Sequence[Dict[str, Any]], buckets: int = 10) -> List[dict]:
    """The cohort's scores as equal-width buckets across 0-100.

    For the drawer, so a percentile has a shape behind it rather than being a
    number a reviewer has to take on faith. Fixed width rather than quantiles:
    the question a reviewer is asking is "how hard was this assessment", and
    equal-width buckets answer it while quantiles hide it by construction.
    """
    members = scored(attempts)
    if not members or buckets < 1:
        return []
    width = 100.0 / buckets
    counts = [0] * buckets
    for a in members:
        value = min(100.0, max(0.0, float(a["overall_score"])))
        # The top of the range belongs to the last bucket, not to a
        # nonexistent eleventh one.
        counts[min(buckets - 1, int(value // width))] += 1
    return [
        {
            "from": round(i * width, 1),
            "to": round((i + 1) * width, 1),
            "count": counts[i],
        }
        for i in range(buckets)
    ]
