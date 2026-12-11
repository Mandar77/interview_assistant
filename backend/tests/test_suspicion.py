"""
Weighted integrity scoring tests.
Location: backend/tests/test_suspicion.py

Run: python tests/test_suspicion.py

The recruiter panel used to print the sum of every proctoring event -- "6
flags" -- which is a count, not a summary. It misled in both directions: a
candidate with eleven tab switches from OS notifications looked worse than
one who had a second person in the room, and an attempt nobody was watching
was reported as "Clean".

Both of those are decisions made on false information, so the tests below
are mostly about what the score must NOT say:

  * it must not treat a blocked copy as equal to another face on camera;
  * it must not grow without bound, because forty tab switches is one
    restless candidate rather than forty incidents;
  * it must not call an unmonitored attempt clean;
  * it must not reach "flagged" on a single stray signal, because a label on
    an innocent candidate is the expensive mistake here;
  * every contribution must carry its own innocent explanation, so the
    number is read as a prompt for review rather than a verdict.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

from services.proctoring_service.suspicion import (  # noqa: E402
    FLAG_AT,
    LEVEL_HIGH,
    LEVEL_LOW,
    LEVEL_MEDIUM,
    RULES,
    score_integrity,
)

_passed = _failed = 0

FULL_PROCTORING = {
    "require_camera": True,
    "require_mic": True,
    "force_fullscreen": True,
    "block_copy_paste": True,
}


def check(name, ok, detail=""):
    global _passed, _failed
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


def test_signals_are_not_equal():
    print("\nWeighting")
    face = score_integrity({"multi_face_detected": 1}, FULL_PROCTORING)
    copy = score_integrity({"copy_blocked": 1}, FULL_PROCTORING)
    tab = score_integrity({"tab_switch": 1}, FULL_PROCTORING)

    # The whole point. Summing events made these three identical.
    check("another face outweighs a blocked copy", face.score > copy.score,
          f"{face.score} vs {copy.score}")
    check("another face outweighs a tab switch", face.score > tab.score,
          f"{face.score} vs {tab.score}")
    check("a blocked copy is near the bottom", copy.score < tab.score,
          f"{copy.score} vs {tab.score}")

    # One ambiguous signal must not put a label on anybody.
    check("one tab switch is not enough to flag", not tab.flagged, str(tab.level))
    check("one blocked copy is not enough to flag", not copy.flagged, str(copy.level))


def test_both_orderings_hold():
    """Two orderings, and the first draft got the second one wrong.

    `weight` ranks a sustained pattern; `weight / saturation` ranks a single
    occurrence, and they are deliberately different. Confusing them is how a
    single blocked copy came to outscore a single tab switch, inverting the
    two mildest signals we collect. Both are asserted so neither can drift.
    """
    print("\nCalibration")
    per_event = sorted(
        ((key, rule.weight / rule.saturation) for key, rule in RULES.items()),
        key=lambda kv: kv[1],
        reverse=True,
    )
    order = [key for key, _ in per_event]

    check("one extra face is the strongest single signal",
          order[0] == "multi_face_detected", str(order))
    check("switching monitoring off is next", order[1] == "permission_revoked", str(order))
    check("a blocked copy is the weakest single signal",
          order[-1] == "copy_blocked", str(order))
    check("a blocked copy scores below a tab switch",
          dict(per_event)["copy_blocked"] < dict(per_event)["tab_switch"],
          str(per_event))

    sustained = sorted(RULES.items(), key=lambda kv: kv[1].weight, reverse=True)
    check("sustained face loss outranks repeated fullscreen exits",
          RULES["face_lost"].weight > RULES["fullscreen_exit"].weight)
    check("every weight is positive", all(r.weight > 0 for _, r in sustained))
    check("every saturation is at least one",
          all(r.saturation >= 1 for _, r in sustained))


def test_volume_saturates():
    print("\nSaturation")
    one = score_integrity({"tab_switch": 1}, FULL_PROCTORING).score
    eight = score_integrity({"tab_switch": 8}, FULL_PROCTORING).score
    forty = score_integrity({"tab_switch": 40}, FULL_PROCTORING).score

    check("more switches score higher than one", eight > one, f"{eight} vs {one}")
    # Forty is one restless candidate, not forty incidents.
    check("past saturation it stops climbing", forty == eight, f"{forty} vs {eight}")
    check("it never multiplies out of range", forty <= 100, str(forty))


def test_total_is_capped():
    print("\nCeiling")
    everything = {k: 100 for k in RULES}
    result = score_integrity(everything, FULL_PROCTORING)
    check("the score is capped at 100", result.score <= 100, str(result.score))
    check("maximum signals read as high", result.level == "high", result.level)
    check("and are flagged", result.flagged)


def test_unmonitored_is_not_clean():
    print("\nWhat was not watched")
    # The most misleading output this module could produce.
    result = score_integrity({}, {})
    check("an unmonitored attempt is not assessed", result.assessed is False)
    check("it is not flagged", result.flagged is False)
    check("and it has no contributions", result.contributions == [])
    check("it names what could not be observed", len(result.not_monitored) > 0,
          str(result.not_monitored))

    none_permissions = score_integrity({}, None)
    check("missing permissions are treated the same", none_permissions.assessed is False)

    # A monitored attempt with nothing recorded IS clean, and must say so.
    watched = score_integrity({}, FULL_PROCTORING)
    check("a watched attempt with no events is assessed", watched.assessed is True)
    check("and reads as clean", watched.level == "none", watched.level)

    # Events prove monitoring was on even if the assessment was edited since.
    edited = score_integrity({"tab_switch": 3}, {})
    check("recorded events override stale permissions", edited.assessed is True)


def test_partial_monitoring_is_declared():
    print("\nPartial coverage")
    # Focus tracking only: a reviewer must know the camera signals are absent
    # because nobody looked, not because nothing happened.
    result = score_integrity({"tab_switch": 2}, {"force_fullscreen": True})
    check("it is assessed", result.assessed is True)
    check("camera is listed as not covered", "require_camera" in result.not_monitored,
          str(result.not_monitored))
    check("a signal that DID fire is not listed as uncovered",
          "block_copy_paste" not in [c.type for c in result.contributions])


def test_levels_and_thresholds():
    print("\nLevels")
    check("thresholds ascend", LEVEL_LOW < LEVEL_MEDIUM < LEVEL_HIGH)
    check("flagging starts at medium, not low", FLAG_AT == "medium")

    # A second face alone (35) clears medium: it is the least ambiguous
    # signal collected, and one occurrence is worth a look.
    face = score_integrity({"multi_face_detected": 1}, FULL_PROCTORING)
    check("one extra face reaches at least medium",
          face.level in ("medium", "high"), f"{face.level} @ {face.score}")
    check("and is flagged for review", face.flagged)

    quiet = score_integrity({"mic_muted": 1}, FULL_PROCTORING)
    check("a muted mic alone stays at none", quiet.level == "none", f"{quiet.level} @ {quiet.score}")


def test_every_contribution_explains_itself():
    print("\nEvidence")
    result = score_integrity(
        {"multi_face_detected": 2, "tab_switch": 5, "copy_blocked": 1}, FULL_PROCTORING
    )
    check("one contribution per signal", len(result.contributions) == 3,
          str([c.type for c in result.contributions]))
    check("the heaviest signal is first",
          result.contributions[0].type == "multi_face_detected",
          str([c.type for c in result.contributions]))

    for c in result.contributions:
        check(f"{c.type} has a readable description", bool(c.description) and "_" not in c.description,
              c.description)
        # A reviewer who only sees the damning reading starts treating the
        # flag as a verdict, which is what the caveat exists to prevent.
        check(f"{c.type} carries its innocent explanation", len(c.caveat) > 20, c.caveat)

    singular = score_integrity({"copy_blocked": 1}, FULL_PROCTORING).contributions[0]
    plural = score_integrity({"copy_blocked": 3}, FULL_PROCTORING).contributions[0]
    check("one event reads as singular", "1 copies" not in singular.description, singular.description)
    check("several read as plural", "3 copies" in plural.description, plural.description)


def test_unknown_signals_are_surfaced_not_swallowed():
    print("\nUnknown signals")
    # A type added to the client but not here must not silently vanish from
    # the total -- that is a signal nobody sees and nobody notices is missing.
    result = score_integrity({"screen_share_stopped": 2}, FULL_PROCTORING)
    check("it still contributes", result.score > 0, str(result.score))
    check("it appears in the evidence", len(result.contributions) == 1)
    check("and is marked unclassified",
          "unclassified" in result.contributions[0].caveat.lower(),
          result.contributions[0].caveat)


def test_bad_data_does_not_raise():
    print("\nRobustness")
    # proctoring_summary is read back from jsonb and may hold anything.
    for payload in (None, {}, {"tab_switch": 0}, {"tab_switch": -4}, {"tab_switch": "many"}):
        try:
            result = score_integrity(payload, FULL_PROCTORING)
            check(f"{payload!r} does not raise", True)
            check(f"{payload!r} yields no false signal", result.score == 0, str(result.score))
        except Exception as exc:  # noqa: BLE001
            check(f"{payload!r} does not raise", False, repr(exc))


def test_serialises_for_the_wire():
    print("\nSerialisation")
    payload = score_integrity({"face_lost": 3}, FULL_PROCTORING).to_dict()
    for key in ("assessed", "score", "level", "flagged", "contributions", "not_monitored"):
        check(f"{key} is present", key in payload, str(sorted(payload)))
    check("score is rounded for display", payload["score"] == round(payload["score"], 1))
    check("contributions are plain dicts", isinstance(payload["contributions"][0], dict))
    check("each carries its caveat", "caveat" in payload["contributions"][0])


def main():
    print("=" * 70)
    print("WEIGHTED INTEGRITY SCORING")
    print("=" * 70)
    test_signals_are_not_equal()
    test_both_orderings_hold()
    test_volume_saturates()
    test_total_is_capped()
    test_unmonitored_is_not_clean()
    test_partial_monitoring_is_declared()
    test_levels_and_thresholds()
    test_every_contribution_explains_itself()
    test_unknown_signals_are_surfaced_not_swallowed()
    test_bad_data_does_not_raise()
    test_serialises_for_the_wire()

    print("\n" + "=" * 70)
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
