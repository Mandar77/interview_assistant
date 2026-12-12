"""
Built-in assessment templates.
Location: backend/services/assessment_service/starters.py

Templates were org-scoped and user-created: you could only use one you had
saved yourself. A new organisation therefore saw an empty list, and the
AI-assisted format -- which is the thing this product does that others do
not -- was reachable only by an author who already knew to turn on
`allow_ai_assistant`, add a coding question and understand what the pairing
with the defence grader buys them. A capability nobody can discover is a
capability nobody has.

These are defined in code rather than seeded into each org's rows. Seeding
would drift: an org created last month keeps whatever the starter said last
month, and improving the wording would mean a migration. Defined here they
are the same everywhere and improve for everyone at once, at the cost of
not being editable -- which is right, because an org that wants to change
one copies it into an assessment and edits that.

Ids are namespaced `starter:` so they cannot collide with the UUIDs the
stored templates use, and so a caller can tell at a glance which kind it
has.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

STARTER_PREFIX = "starter:"


def _question(**kw: Any) -> Dict[str, Any]:
    """A question dict with the ids the Assessment model expects."""
    base = {
        "options": None,
        "starter_code": None,
        "test_cases": None,
        "expected_duration_mins": 20,
        "scoring_mode": "manual",
        "max_score": 10.0,
        "skill_tags": [],
        "evaluation_criteria": [],
    }
    base.update(kw)
    return base


_TWO_SUM = _question(
    id="q-coding",
    type="coding",
    prompt=(
        "Given a list of integers and a target, return the indices of the two "
        "numbers that add up to the target.\n\n"
        "Input: the first line is n, the second is n space-separated integers, "
        "the third is the target.\n"
        "Output: the two indices, space-separated.\n\n"
        "Example:\n  Input: 4 / 2 7 11 15 / 9\n  Output: 0 1"
    ),
    starter_code={
        "python": (
            "def two_sum(nums, target):\n"
            "    # Your code here\n"
            "    pass\n\n\n"
            "n = int(input())\n"
            "nums = list(map(int, input().split()))\n"
            "target = int(input())\n"
            "print(' '.join(map(str, two_sum(nums, target))))\n"
        )
    },
    test_cases=[
        {"input": "4\n2 7 11 15\n9", "expected_output": "0 1",
         "description": "Example", "is_hidden": False},
        {"input": "2\n3 3\n6", "expected_output": "0 1",
         "description": "Duplicate values", "is_hidden": True},
    ],
    skill_tags=["python", "arrays", "hash maps"],
    evaluation_criteria=["correctness", "time complexity", "edge cases"],
)


STARTERS: List[Dict[str, Any]] = [
    {
        "id": f"{STARTER_PREFIX}ai-assisted-coding",
        "name": "AI-assisted coding screen",
        "description": (
            "The candidate may use the in-IDE assistant, including agent mode, "
            "and is then asked to explain the code out loud. Their explanation "
            "is graded against what they actually submitted, and you see how "
            "much of it came from the agent. Measures whether someone can "
            "direct an assistant and account for the result."
        ),
        "sections": [{"id": "s-coding", "title": "Coding", "questions": [_TWO_SUM]}],
        "permissions": {
            "allow_ai_assistant": True,
            # The half that makes the first half a measurement. Without it
            # this template reports AI usage, which is what every competitor
            # already does; with it the candidate has to account for the
            # code, and the explanation is graded against what they actually
            # submitted. The description below promises exactly this, and
            # for a while it promised it without this line being here.
            "require_code_defence": True,
            # Copy/paste blocking is deliberately OFF. Pasting from the
            # assistant is the point of this format; blocking it would
            # contradict the thing being measured and generate integrity
            # flags for behaviour the assessment invites.
            "block_copy_paste": False,
            "block_tab_switch": False,
            "require_camera": False,
            "require_mic": True,
            "force_fullscreen": False,
            "watermark": True,
        },
    },
    {
        "id": f"{STARTER_PREFIX}classic-coding",
        "name": "Classic coding screen",
        "description": (
            "The same problem, unaided. No assistant, copy and paste blocked, "
            "fullscreen enforced. Measures whether someone can write it "
            "themselves. Useful as a comparison against the AI-assisted "
            "version of the same question."
        ),
        "sections": [{"id": "s-coding", "title": "Coding", "questions": [_TWO_SUM]}],
        "permissions": {
            "allow_ai_assistant": False,
            # Off here, so the comparison between the two templates isolates
            # one variable: the assistant. An author who wants an unaided
            # screen that still asks people to explain their work turns this
            # on in the builder.
            "require_code_defence": False,
            "block_copy_paste": True,
            "block_tab_switch": True,
            "require_camera": False,
            "require_mic": True,
            "force_fullscreen": True,
            "watermark": True,
        },
    },
]


def is_starter(template_id: str) -> bool:
    return bool(template_id) and template_id.startswith(STARTER_PREFIX)


def get_starter(template_id: str) -> Optional[Dict[str, Any]]:
    """The built-in template with this id, or None."""
    return next((t for t in STARTERS if t["id"] == template_id), None)


def starters_for(org_id: str) -> List[Dict[str, Any]]:
    """The built-ins, shaped like a stored template for one org.

    `org_id` is stamped on so the response validates against the same model
    as a saved template and a client needs no special case to render them.
    `built_in` marks them, because a client SHOULD special-case the one
    thing that matters: these cannot be deleted or edited.
    """
    return [
        {
            **t,
            "org_id": org_id,
            "built_in": True,
            # Stable and early, so built-ins sort above an org's own
            # templates in a list ordered by creation.
            "created_at": "1970-01-01T00:00:00Z",
        }
        for t in STARTERS
    ]
