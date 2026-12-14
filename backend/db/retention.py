"""
Deleting data once keeping it stops being justified.
Location: backend/db/retention.py

Why this became urgent on 13 Dec 2026
-------------------------------------
Until Supabase was switched on, platform data lived on Render's ephemeral
disk and vanished on every redeploy. Retention was moot: the platform forgot
everything roughly hourly, which is a terrible durability story and an
accidentally excellent retention one.

Now it persists. A candidate's submitted code, their spoken defence
transcript, every proctoring event recorded about them, and every assistant
turn they typed are kept for ever by default, on a free tier with 500 MB.
Nothing ages out and nothing ever will without this.

The shape of the risk, stated plainly
-------------------------------------
Deleting an employer's hiring record by surprise is far worse than keeping it
too long. So **retention is off unless configured**: an unset window means
keep for ever, and a deployment that never sets one behaves exactly as it
does today. There is no default number here, because a default would decide
somebody's retention policy for them and they would discover it by losing
data.

Four rules
----------
**Count from the terminal event, not from creation.** An attempt's clock
starts when it was submitted; an audit entry's when it was written. An
attempt still in progress has no age yet, and cannot be swept at all.

**Never delete something still in flight.** An attempt nobody has decided on
is still work, however old. Retention applies to records that have finished
being useful, which is why `undecided_grace_days` exists as a separate, and
separately long, window.

**Delete dependents with the parent.** A deleted attempt leaves proctoring
events and assistant turns keyed to an id that no longer resolves -- rows
nobody can reach, nobody can export, and nobody will ever delete. Orphans are
the same leak in a quieter place.

**Say what would happen before it does.** `plan()` is pure and returns the
decision for every row, including the ones it is declining to touch and why.
The endpoint defaults to a dry run, so the destructive path has to be asked
for in words.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

#: Collections this module is willing to age out, and the field whose
#: timestamp starts the clock. A collection absent from here is never swept,
#: which is the safe direction for the list to be wrong in.
CLOCKS: Dict[str, str] = {
    "attempts": "submitted_at",
    "audit_log": "at",
    "org_invites": "created_at",
}

#: How many rows one sweep may delete. A retention sweep that tries to remove
#: ten thousand rows on a 0.1-CPU instance times out halfway and leaves the
#: data in an unknown state; a small batch run often converges just as well
#: and is interruptible at any point.
DEFAULT_BATCH = 50
MAX_BATCH = 500


@dataclass(frozen=True)
class Policy:
    """How long each class of record is kept. None means for ever."""

    attempts_days: Optional[int] = None
    audit_days: Optional[int] = None
    invites_days: Optional[int] = None
    #: An attempt nobody has decided on is still somebody's open work. It is
    #: kept at least this long REGARDLESS of attempts_days, so a short
    #: retention window cannot delete a candidate the employer has not got to
    #: yet. Only applies once a decision exists... which is the point: until
    #: then, this is the window that governs.
    undecided_grace_days: int = 180

    @property
    def configured(self) -> bool:
        """Whether anything at all ages out under this policy."""
        return any(
            isinstance(v, int) and v > 0
            for v in (self.attempts_days, self.audit_days, self.invites_days)
        )

    def window_for(self, collection: str) -> Optional[int]:
        days = {
            "attempts": self.attempts_days,
            "audit_log": self.audit_days,
            "org_invites": self.invites_days,
        }.get(collection)
        return days if isinstance(days, int) and days > 0 else None

    def to_dict(self) -> dict:
        return {
            "attempts_days": self.attempts_days,
            "audit_days": self.audit_days,
            "invites_days": self.invites_days,
            "undecided_grace_days": self.undecided_grace_days,
            "configured": self.configured,
        }


@dataclass
class Verdict:
    """What should happen to one row, and why."""

    collection: str
    id: str
    delete: bool
    reason: str
    #: Rows that go with it. Empty for everything but attempts.
    dependents: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "collection": self.collection,
            "id": self.id,
            "delete": self.delete,
            "reason": self.reason,
            "dependents": self.dependents,
        }


def parse_time(value: Any) -> Optional[datetime]:
    """An ISO timestamp as an aware datetime, or None if it is not one.

    Unparseable means "no clock", which means never swept. A row with a
    corrupt timestamp is a row to look at by hand, not one to delete on a
    guess about what the string meant.
    """
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def age_days(value: Any, *, now: datetime) -> Optional[float]:
    """How old this timestamp is, or None when there is no usable one."""
    moment = parse_time(value)
    if moment is None:
        return None
    return (now - moment).total_seconds() / 86400.0


def plan_attempt(
    attempt: Dict[str, Any],
    *,
    policy: Policy,
    decided: bool,
    now: datetime,
) -> Verdict:
    """Whether one attempt is due, with the reason either way."""
    attempt_id = str(attempt.get("id") or "")
    window = policy.window_for("attempts")

    if window is None:
        return Verdict("attempts", attempt_id, False, "no retention window is set")

    age = age_days(attempt.get("submitted_at"), now=now)
    if age is None:
        # Still in progress, or finalised without a timestamp. The expiry
        # sweep owns the first case; neither is retention's to delete.
        return Verdict("attempts", attempt_id, False, "not submitted, so it has no age")

    if not decided:
        # Still somebody's open work. The grace window governs instead, and
        # it is deliberately the longer of the two.
        if age < policy.undecided_grace_days:
            return Verdict(
                "attempts", attempt_id, False,
                f"undecided and {age:.0f} days old, inside the "
                f"{policy.undecided_grace_days}-day grace window",
            )
        return Verdict(
            "attempts", attempt_id, True,
            f"undecided but {age:.0f} days old, past the "
            f"{policy.undecided_grace_days}-day grace window",
        )

    if age < window:
        return Verdict(
            "attempts", attempt_id, False,
            f"decided and {age:.0f} days old, inside the {window}-day window",
        )
    return Verdict(
        "attempts", attempt_id, True,
        f"decided and {age:.0f} days old, past the {window}-day window",
    )


def plan_row(
    collection: str,
    row: Dict[str, Any],
    *,
    policy: Policy,
    now: datetime,
) -> Verdict:
    """Whether one audit entry or invite is due."""
    row_id = str(row.get("id") or "")
    window = policy.window_for(collection)
    if window is None:
        return Verdict(collection, row_id, False, "no retention window is set")

    clock = CLOCKS.get(collection)
    if clock is None:
        return Verdict(collection, row_id, False, "this collection is never swept")

    age = age_days(row.get(clock), now=now)
    if age is None:
        return Verdict(collection, row_id, False, f"no usable {clock} to age from")

    if age < window:
        return Verdict(collection, row_id, False,
                       f"{age:.0f} days old, inside the {window}-day window")
    return Verdict(collection, row_id, True,
                   f"{age:.0f} days old, past the {window}-day window")


def summarise(verdicts: Sequence[Verdict]) -> Dict[str, Any]:
    """Counts a reader can act on, per collection.

    `kept` is reported beside `due` on purpose. A sweep that says it deleted
    four rows and nothing else tells an operator nothing about whether the
    policy is doing what they meant.
    """
    out: Dict[str, Any] = {}
    for verdict in verdicts:
        bucket = out.setdefault(verdict.collection, {"due": 0, "kept": 0, "dependents": 0})
        if verdict.delete:
            bucket["due"] += 1
            bucket["dependents"] += len(verdict.dependents)
        else:
            bucket["kept"] += 1
    return out


def clamp_batch(limit: Any) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = DEFAULT_BATCH
    return max(1, min(value, MAX_BATCH))


def cutoff(days: int, *, now: Optional[datetime] = None) -> str:
    """The timestamp a row must predate to be due. For logs and messages."""
    moment = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    return moment.isoformat().replace("+00:00", "Z")
