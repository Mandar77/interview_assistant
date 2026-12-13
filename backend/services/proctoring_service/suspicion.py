"""
Weighted integrity scoring over proctoring events.
Location: backend/services/proctoring_service/suspicion.py

What this replaces
------------------
The recruiter panel summed every proctoring event into one number and showed
"6 flags". That treats a blocked copy as equal to three lost faces and a
second person appearing on camera, which is not a summary, it is a count. A
recruiter reading it has to open the drawer and re-derive the meaning by
hand, every time, and the number on the table actively misleads in both
directions: a candidate with eleven tab switches from OS notifications looks
worse than one who had somebody else in the room.

What this is, and what it is not
--------------------------------
A heuristic over coarse browser signals, and nothing more. Every signal here
has an innocent explanation:

  * `tab_switch` fires on OS dialogs, notification banners and a second
    monitor waking up. It is the noisiest signal we collect;
  * `face_lost` fires on bad lighting, a laptop camera angle, or someone
    rubbing their eyes;
  * `copy_blocked` fires when a candidate copies the question to re-read it.

So the output is a prompt for human review, never a verdict. The wording
follows CodeSignal's, which is careful for the same reason: a flag "does not
mean a test-taker definitely cheated". Nothing here auto-rejects anybody, and
nothing here changes a score -- integrity and performance stay separate
numbers, exactly as proctoring is kept out of scoring upstream.

Two design choices worth stating
--------------------------------
**Saturation, not multiplication.** Forty tab switches is not forty times one
tab switch; it is one restless candidate. Each signal contributes
`weight * min(1, count / saturation)`, so volume stops mattering past the
point where it has already told you what it is going to tell you.

There are therefore TWO orderings to keep straight, and the tests check both
because the first draft got the second one wrong:

  * `weight` ranks signals by how much a *sustained* pattern matters. Face
    loss (15) outranks leaving fullscreen (12), because repeatedly dropping
    out of frame says more than repeatedly losing fullscreen.
  * `weight / saturation` ranks them by how much ONE occurrence matters, and
    is not the same order. One deliberate fullscreen exit (3.0) says more
    than one lost face (2.5), because face loss is noisy enough that a single
    instance means almost nothing.

Getting these confused is how a single blocked copy ended up outscoring a
single tab switch in the first version, which inverts the intended reading
of the two mildest signals we collect.

**No proctoring means NOT ASSESSED, not clean.** An assessment that never
asked for a camera cannot produce a face event, and the absence of evidence
is not evidence of absence. The panel used to show "Clean" for candidates
nobody was watching, which is the most misleading output this module could
produce. Those attempts now report level=None with assessed=False.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SignalRule:
    """How much one kind of event is worth, and when it stops counting."""

    weight: float
    #: Count at which this signal contributes its full weight.
    saturation: int
    #: Shown to the recruiter beside the contribution, so a number is never
    #: presented without the reason it exists.
    singular: str
    plural: str
    #: The innocent explanation, shown alongside. A reviewer who only ever
    #: sees the damning reading will start treating the flag as a verdict.
    caveat: str
    #: Which proctoring permission has to be on for this to be observable.
    requires: Optional[str] = None


# Weights are ordered by how hard the behaviour is to explain innocently, not
# by how often it happens. Another face on camera is near-unambiguous;
# a tab switch is nearly meaningless on its own.
RULES: Dict[str, SignalRule] = {
    "multi_face_detected": SignalRule(
        weight=35, saturation=1,
        singular="another face was visible", plural="another face was visible {n} times",
        caveat="A reflection, a poster or someone walking past can trigger this.",
        requires="require_camera",
    ),
    "permission_revoked": SignalRule(
        weight=30, saturation=1,
        singular="monitoring was switched off", plural="monitoring was switched off {n} times",
        caveat="A browser can also drop a permission on its own after a device change.",
    ),
    "paste_blocked": SignalRule(
        weight=20, saturation=3,
        singular="a paste was blocked", plural="{n} pastes were blocked",
        caveat="Candidates paste their own notes and earlier answers too.",
        requires="block_copy_paste",
    ),
    "face_lost": SignalRule(
        weight=15, saturation=6,
        singular="the camera lost their face", plural="the camera lost their face {n} times",
        caveat="Lighting, camera angle and looking down at a keyboard all cause this.",
        requires="require_camera",
    ),
    "fullscreen_exit": SignalRule(
        weight=12, saturation=4,
        singular="they left fullscreen", plural="they left fullscreen {n} times",
        caveat="An OS dialog or a notification can drop fullscreen without any action.",
        requires="force_fullscreen",
    ),
    "tab_switch": SignalRule(
        weight=10, saturation=8,
        singular="the window lost focus", plural="the window lost focus {n} times",
        caveat="The noisiest signal here: OS dialogs and notifications both fire it.",
        # useProctoring installs the visibilitychange and blur listeners only
        # when block_tab_switch is on, so an assessment without it can never
        # produce this event. Declaring that puts it in `not_monitored`
        # instead of leaving a reviewer to infer focus WAS watched.
        requires="block_tab_switch",
    ),
    "copy_blocked": SignalRule(
        weight=6, saturation=6,
        singular="a copy was blocked", plural="{n} copies were blocked",
        caveat="Usually the question being copied to re-read, which is not misconduct.",
        requires="block_copy_paste",
    ),
    "mic_muted": SignalRule(
        weight=5, saturation=3,
        singular="the microphone was muted", plural="the microphone was muted {n} times",
        caveat="Often an accidental keypress or a headset's own mute button.",
        requires="require_mic",
    ),
}

#: Weight of a confirmed match with another submission.
#:
#: Not in RULES, on purpose. Everything there is a count of events on one
#: attempt; this is a continuous measure over a PAIR, it has no saturation,
#: and attributing it to one of the two is arbitrary -- nothing here knows
#: which of them copied. It is passed in separately and contributes
#: separately, and the panel names the other attempt.
#:
#: 45 is below `multi_face_detected` (35, but saturating at one event) only
#: in the sense that a single match alone reaches "medium" and not "high".
#: That is deliberate: a match is a reason to open two files side by side,
#: not a conclusion, and the thing that turns it into one is a human
#: reading them.
SIMILARITY_WEIGHT = 45.0

#: Below this the match is not scored at all. Mirrors similarity.NOTABLE --
#: the point measured as the weakest true copy. A pair that merely looks
#: alike contributes nothing.
SIMILARITY_FLOOR = 0.8

# Thresholds. Deliberately generous at the bottom: one stray tab switch must
# not put a label on anybody.
LEVEL_LOW = 10
LEVEL_MEDIUM = 30
LEVEL_HIGH = 60

#: At or above this level the attempt is surfaced for review. Matches the
#: convention the Coding Report uses -- "flagged" means look, not guilty.
FLAG_AT = "medium"

_LEVEL_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}


#: Permissions the builder offers that NO signal depends on.
#:
#: `require_screen_share` is the whole list. Nothing anywhere captures a
#: candidate's screen during an employer assessment: `ScreenCaptureManager`
#: exists, but it is mounted only in the practice interview and feeds diagram
#: analysis on system-design questions -- it was never proctoring, on any
#: path. Switching this on used to make an attempt count as MONITORED, so a
#: screen-share-only assessment reported `assessed: True`, scored zero and
#: rendered as "Clean" while nothing watched it. That is the precise outcome
#: this module exists to prevent, stated in its own header: no proctoring
#: means NOT ASSESSED, not clean.
PERMISSIONS_WITHOUT_SIGNALS: Tuple[str, ...] = ("require_screen_share",)


@dataclass
class Contribution:
    type: str
    count: int
    points: float
    description: str
    caveat: str


@dataclass
class SuspicionResult:
    """What the recruiter panel renders."""

    #: False when nothing was being watched. Not the same as a clean result.
    assessed: bool
    score: float
    level: str  # none | low | medium | high
    flagged: bool
    contributions: List[Contribution] = field(default_factory=list)
    #: Which signals could not have fired, because the assessment never asked
    #: for the permission behind them. Shown so a reviewer knows what the
    #: score does NOT cover.
    not_monitored: List[str] = field(default_factory=list)
    #: Permissions the author DID switch on that capture nothing. Distinct
    #: from the list above, which is about what was never asked for.
    unrecorded: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "assessed": self.assessed,
            "score": round(self.score, 1),
            "level": self.level,
            "flagged": self.flagged,
            "contributions": [
                {
                    "type": c.type,
                    "count": c.count,
                    "points": round(c.points, 1),
                    "description": c.description,
                    "caveat": c.caveat,
                }
                for c in self.contributions
            ],
            "not_monitored": self.not_monitored,
            "unrecorded": self.unrecorded,
        }


def _level_for(score: float) -> str:
    if score >= LEVEL_HIGH:
        return "high"
    if score >= LEVEL_MEDIUM:
        return "medium"
    if score >= LEVEL_LOW:
        return "low"
    return "none"


def _monitoring_enabled(permissions: Optional[dict]) -> bool:
    """Was anything actually being watched?

    Tab-switch and focus tracking run whenever an attempt is in progress, so
    an attempt is 'monitored' if any permission is on OR if we have focus
    events to go on. The caller passes the assessment's permissions; an empty
    dict means the author turned nothing on.
    """
    if not permissions:
        return False
    # Every permission here gates a signal in RULES. `require_screen_share`
    # is deliberately absent: see PERMISSIONS_WITHOUT_SIGNALS. A permission
    # that observes nothing cannot make an attempt observed.
    return any(
        bool(permissions.get(key))
        for key in (
            "require_mic",
            "require_camera",
            "force_fullscreen",
            "block_tab_switch",
            "block_copy_paste",
        )
    )


def _unrecorded(permissions: Optional[dict]) -> List[str]:
    """Permissions switched ON that capture nothing.

    Reported separately from `not_monitored`, which means "never asked for".
    An author who turned screen sharing on asked for something and got
    nothing, and a reviewer reading a list of what is NOT covered will
    otherwise infer that whatever is missing from it IS.
    """
    if not permissions:
        return []
    return [key for key in PERMISSIONS_WITHOUT_SIGNALS if permissions.get(key)]


def _scoreable_match(similarity: Optional[dict]) -> Optional[dict]:
    """The match, if it is one this module is willing to put points on.

    Three ways to be ignored, and the third is the important one:
      * there was no comparison;
      * the match is below the floor, so it is two people writing the
        idiomatic answer;
      * both candidates had the assistant available, which explains an
        identical answer without either of them knowing the other exists.
    """
    if not similarity:
        return None
    if similarity.get("assistant_explains"):
        return None
    share = similarity.get("similarity")
    if not isinstance(share, (int, float)) or share < SIMILARITY_FLOOR:
        return None
    return similarity


def score_integrity(
    summary: Optional[Dict[str, int]],
    permissions: Optional[dict] = None,
    similarity: Optional[dict] = None,
) -> SuspicionResult:
    """Turn a count-per-event-type into a weighted, explained assessment.

    `summary` is the aggregate already stored on the attempt
    (proctoring_summary), so this costs nothing extra to compute and works
    for attempts recorded before this module existed.

    `similarity` is this attempt's strongest match against another
    submission, as `similarity.Match.to_dict()`, or None when no comparison
    was run. It is the one signal here that is not a browser event, and the
    only one that can raise a score on an assessment with no proctoring at
    all -- comparing two files needs no camera.

    A match the assistant explains contributes NOTHING. Two candidates who
    both asked an agent for the same problem get back the same code without
    having met, and on an assessment that permits the assistant that is the
    expected outcome. Scoring it would penalise candidates for using a tool
    they were told they could use, and would do it invisibly, inside a
    number labelled "integrity".
    """
    counts = {k: int(v) for k, v in (summary or {}).items() if isinstance(v, (int, float)) and v > 0}

    scored_match = _scoreable_match(similarity)

    monitored = _monitoring_enabled(permissions)
    # Events we actually received prove monitoring was on, whatever the
    # stored permissions say -- an assessment may have been edited since.
    if counts:
        monitored = True
    # A cross-submission comparison needs no permission and no camera. An
    # assessment with every guardrail off can still produce this one, and
    # reporting "not assessed" next to a confirmed match would be the worst
    # output in the module.
    if scored_match is not None:
        monitored = True

    if not monitored:
        return SuspicionResult(
            assessed=False, score=0.0, level="none", flagged=False,
            not_monitored=sorted({r.requires for r in RULES.values() if r.requires}),
            unrecorded=_unrecorded(permissions),
        )

    contributions: List[Contribution] = []
    total = 0.0
    for event_type, count in counts.items():
        rule = RULES.get(event_type)
        if rule is None:
            # An event type added to the client but not here. Counting it as
            # zero is wrong -- it would silently vanish from the total -- and
            # guessing a weight is worse. Surface it at a nominal weight so a
            # reviewer sees it and someone notices the gap.
            contributions.append(
                Contribution(
                    type=event_type, count=count, points=5.0,
                    description=f"{count} x {event_type.replace('_', ' ')}",
                    caveat="This signal has no weighting yet; treat it as unclassified.",
                )
            )
            total += 5.0
            continue

        points = rule.weight * min(1.0, count / rule.saturation)
        description = (
            rule.singular if count == 1 else rule.plural.format(n=count)
        )
        contributions.append(
            Contribution(
                type=event_type, count=count, points=points,
                description=description[0].upper() + description[1:],
                caveat=rule.caveat,
            )
        )
        total += points

    if scored_match is not None:
        share = scored_match["similarity"]
        other = scored_match.get("other_attempt_id") or "another candidate"
        # Ramped from the floor, not a step. A 0.82 match and a 1.00 match
        # are different findings, and a cliff at the threshold would make
        # the score jump on a difference the measure cannot resolve.
        ramp = (share - SIMILARITY_FLOOR) / (1.0 - SIMILARITY_FLOOR)
        points = SIMILARITY_WEIGHT * min(1.0, max(0.0, ramp)) ** 0.5
        contributions.append(
            Contribution(
                type="submission_match",
                count=1,
                points=points,
                description=(
                    f"{round(share * 100)}% of their code matches attempt {other}"
                ),
                caveat=(
                    "Shared starter code and the idiomatic answer are removed "
                    "before comparing, but convergent solutions to a small "
                    "problem still look alike. Open both side by side before "
                    "concluding anything, and note that this cannot say which "
                    "of the two wrote it first."
                ),
            )
        )
        total += points

    # Capped, because a score above 100 says nothing a score of 100 does not.
    total = min(100.0, total)
    # Heaviest first: a reviewer with ten seconds should see the strongest
    # signal, not the alphabetically first one.
    contributions.sort(key=lambda c: c.points, reverse=True)

    level = _level_for(total)
    return SuspicionResult(
        assessed=True,
        score=total,
        level=level,
        flagged=_LEVEL_ORDER[level] >= _LEVEL_ORDER[FLAG_AT],
        contributions=contributions,
        not_monitored=sorted(
            {
                r.requires
                for key, r in RULES.items()
                if r.requires and not (permissions or {}).get(r.requires) and key not in counts
            }
        ),
        unrecorded=_unrecorded(permissions),
    )
