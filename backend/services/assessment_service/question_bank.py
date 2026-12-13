"""
A reusable library of questions, instead of a copy inside each assessment.
Location: backend/services/assessment_service/question_bank.py

The problem
-----------
Questions only ever existed INSIDE an assessment. The one way to reuse
anything was `save-as-template`, which copies a whole assessment -- so
borrowing one good coding question meant taking its proctoring settings, its
other four questions and its title along with it, then deleting the parts you
did not want. An author who wrote a well-calibrated question had nowhere to
put it, and an author looking for one had nowhere to look.

Two shapes, one list
--------------------
Built-ins live in code, like the starter templates and for the same reason: a
bank that starts empty is a bank nobody opens twice, and the discoverability
problem templates had before `starters.py` was exactly this one. Seeding them
into each org's rows would drift -- an org created last month keeps whatever
the question said last month -- so they are defined here, identical
everywhere, and marked `built_in` because the one thing a client must know
about them is that they cannot be edited or deleted.

An org's own questions are rows, saved from the builder.

What this module will not do
----------------------------
**It does not rate its own difficulty.** `difficulty` is what the author
said, and `None` when nobody said anything. Guessing from prompt length or
keyword counts would produce a confident label over no evidence, and a
difficulty filter is only useful if the labels mean something.

**It does not count usage it cannot see.** There is no "used 14 times"
anywhere here. A question copied into an assessment is a copy -- editing the
bank entry afterwards does not change it, and the assessment keeps no link
back. Reporting a usage count would be reporting a number for a relationship
that is not stored.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

BUILTIN_PREFIX = "builtin:"

#: Difficulty labels an author may set. Anything else is treated as unset --
#: an unrecognised label is less useful than an honest blank.
DIFFICULTIES = ("easy", "medium", "hard")

MAX_TITLE_CHARS = 160
MAX_TAGS = 12
MAX_TAG_CHARS = 40


def _entry(**kw: Any) -> Dict[str, Any]:
    """A bank entry with every field a client can rely on being present."""
    base: Dict[str, Any] = {
        "title": "",
        "difficulty": None,
        "tags": [],
        "type": "coding",
        "prompt": "",
        "options": None,
        "starter_code": None,
        "test_cases": None,
        "expected_duration_mins": 20,
        "scoring_mode": "manual",
        "max_score": 10.0,
        "skill_tags": [],
        "evaluation_criteria": [],
        "built_in": False,
    }
    base.update(kw)
    return base


BUILTINS: List[Dict[str, Any]] = [
    _entry(
        id=f"{BUILTIN_PREFIX}two-sum",
        title="Two sum",
        difficulty="easy",
        tags=["arrays", "hash maps", "python"],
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
    ),
    _entry(
        id=f"{BUILTIN_PREFIX}balanced-brackets",
        title="Balanced brackets",
        difficulty="easy",
        tags=["stacks", "strings", "python"],
        type="coding",
        prompt=(
            "Decide whether a string of brackets is balanced. The string may "
            "contain (), [] and {}.\n\n"
            "Input: one line, the string.\n"
            "Output: true or false.\n\n"
            "Example:\n  Input: ([]{})\n  Output: true"
        ),
        starter_code={
            "python": (
                "def is_balanced(s):\n"
                "    # Your code here\n"
                "    pass\n\n\n"
                "print('true' if is_balanced(input()) else 'false')\n"
            )
        },
        test_cases=[
            {"input": "([]{})", "expected_output": "true",
             "description": "Nested and balanced", "is_hidden": False},
            {"input": "(]", "expected_output": "false",
             "description": "Mismatched pair", "is_hidden": False},
            {"input": "(((", "expected_output": "false",
             "description": "Never closed", "is_hidden": True},
        ],
        skill_tags=["python", "stacks", "strings"],
        evaluation_criteria=["correctness", "edge cases"],
    ),
    _entry(
        id=f"{BUILTIN_PREFIX}merge-intervals",
        title="Merge overlapping intervals",
        difficulty="medium",
        tags=["sorting", "intervals", "python"],
        type="coding",
        prompt=(
            "Merge a list of intervals so that no two overlap.\n\n"
            "Input: the first line is n, then n lines of two integers.\n"
            "Output: the merged intervals, one per line, in ascending order.\n\n"
            "Example:\n  Input: 3 / 1 3 / 2 6 / 8 10\n  Output: 1 6 / 8 10"
        ),
        starter_code={
            "python": (
                "def merge(intervals):\n"
                "    # Your code here\n"
                "    pass\n\n\n"
                "n = int(input())\n"
                "intervals = [tuple(map(int, input().split())) for _ in range(n)]\n"
                "for a, b in merge(intervals):\n"
                "    print(a, b)\n"
            )
        },
        test_cases=[
            {"input": "3\n1 3\n2 6\n8 10", "expected_output": "1 6\n8 10",
             "description": "One overlap", "is_hidden": False},
            {"input": "2\n1 4\n4 5", "expected_output": "1 5",
             "description": "Touching at the boundary", "is_hidden": True},
        ],
        skill_tags=["python", "sorting", "intervals"],
        evaluation_criteria=["correctness", "sorting", "boundary handling"],
    ),
    _entry(
        id=f"{BUILTIN_PREFIX}debug-a-regression",
        title="Account for a regression you shipped",
        difficulty="medium",
        tags=["behavioural", "incidents", "ownership"],
        type="video_answer",
        prompt=(
            "Describe a change you shipped that broke something. What did it "
            "break, how did you find out, and what did you change afterwards so "
            "that class of break could not happen again?"
        ),
        expected_duration_mins=5,
        scoring_mode="ai",
        max_score=10.0,
        skill_tags=["communication", "ownership"],
        evaluation_criteria=[
            "names a specific change rather than a category",
            "describes how it was detected, not only that it was",
            "the fix addresses the class, not the instance",
        ],
    ),
    _entry(
        id=f"{BUILTIN_PREFIX}rate-limiter-design",
        title="Design a rate limiter",
        difficulty="hard",
        tags=["system design", "distributed systems"],
        type="system_design",
        prompt=(
            "Design a rate limiter for a public API: 1,000 requests per minute "
            "per API key, across several application servers. Cover where the "
            "counters live, what happens when that store is unreachable, and "
            "what a client is told when it is limited."
        ),
        expected_duration_mins=25,
        scoring_mode="ai",
        max_score=10.0,
        skill_tags=["system design", "distributed systems"],
        evaluation_criteria=[
            "state is shared rather than per-server",
            "says what happens when the counter store is down",
            "the client is told something actionable",
        ],
    ),
]


def is_builtin(entry_id: Optional[str]) -> bool:
    return bool(entry_id) and str(entry_id).startswith(BUILTIN_PREFIX)


def builtins_for(org_id: str) -> List[Dict[str, Any]]:
    """The built-ins, shaped like one of this org's own rows.

    `org_id` is stamped on so a response validates against the same model as
    a saved entry and a client needs no special case to render them. The
    stable, early `created_at` sorts them above an org's own in a list
    ordered by creation.
    """
    return [
        {**e, "org_id": org_id, "built_in": True, "created_at": "1970-01-01T00:00:00Z"}
        for e in BUILTINS
    ]


def get_builtin(entry_id: str) -> Optional[Dict[str, Any]]:
    return next((e for e in BUILTINS if e["id"] == entry_id), None)


def clean_tags(raw: Any) -> List[str]:
    """Lowercased, trimmed, de-duplicated, capped, order preserved.

    Case-folded because a bank where "Arrays" and "arrays" are different tags
    is a bank where half your questions are invisible to the filter you just
    typed. Order is kept so the author's first tag stays first.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    out: List[str] = []
    for tag in raw:
        # `str(None)` is "None", which would file a null as a tag reading
        # "none" -- a tag that looks deliberate and matches nothing anybody
        # meant.
        if tag is None or isinstance(tag, bool):
            continue
        cleaned = str(tag).strip().lower()[:MAX_TAG_CHARS]
        if cleaned and cleaned not in out:
            out.append(cleaned)
        if len(out) >= MAX_TAGS:
            break
    return out


def clean_difficulty(raw: Any) -> Optional[str]:
    """What the author said, or None.

    Never inferred. A label guessed from prompt length is a confident claim
    over no evidence, and a difficulty filter is only worth having if the
    labels mean something.
    """
    value = str(raw).strip().lower() if raw is not None else ""
    return value if value in DIFFICULTIES else None


def matches(
    entry: Dict[str, Any],
    *,
    query: str = "",
    tags: Sequence[str] = (),
    difficulty: Optional[str] = None,
    qtype: Optional[str] = None,
) -> bool:
    """Whether one entry survives the filters the author has set.

    Tags are ANDed: picking "python" and "sorting" means a question about
    both, because a bank search that widens as you add terms is one that gets
    less useful the more you tell it.
    """
    if difficulty and entry.get("difficulty") != difficulty:
        return False
    if qtype and entry.get("type") != qtype:
        return False
    entry_tags = {str(t).lower() for t in entry.get("tags") or []}
    if any(t.lower() not in entry_tags for t in tags):
        return False
    if query:
        needle = query.strip().lower()
        haystack = " ".join(
            [
                str(entry.get("title") or ""),
                str(entry.get("prompt") or ""),
                " ".join(str(t) for t in entry.get("tags") or []),
                " ".join(str(t) for t in entry.get("skill_tags") or []),
            ]
        ).lower()
        if needle and needle not in haystack:
            return False
    return True


def all_tags(entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every tag in the bank with how many entries carry it, commonest first.

    So the filter can be a list of real tags rather than a free-text box that
    silently matches nothing when you guess the wrong word.
    """
    counts: Dict[str, int] = {}
    for entry in entries:
        for tag in entry.get("tags") or []:
            key = str(tag).lower()
            counts[key] = counts.get(key, 0) + 1
    return [
        {"tag": tag, "count": counts[tag]}
        for tag in sorted(counts, key=lambda t: (-counts[t], t))
    ]


def to_question(entry: Dict[str, Any], *, question_id: str) -> Dict[str, Any]:
    """A bank entry as a question to put in an assessment.

    A copy, deliberately and with a fresh id. Editing the bank entry later
    does not reach back into assessments already built from it, and an
    assessment already sent to candidates must not change underneath them
    because somebody tidied up the library.

    The bank's own fields -- title, tags, difficulty -- are left behind:
    they are how an author FINDS a question, not part of what a candidate
    is asked.
    """
    return {
        "id": question_id,
        "type": entry.get("type", "coding"),
        "prompt": entry.get("prompt", ""),
        "options": entry.get("options"),
        "starter_code": entry.get("starter_code"),
        "test_cases": entry.get("test_cases"),
        "expected_duration_mins": entry.get("expected_duration_mins", 20),
        "scoring_mode": entry.get("scoring_mode", "manual"),
        "max_score": entry.get("max_score", 10.0),
        "skill_tags": list(entry.get("skill_tags") or []),
        "evaluation_criteria": list(entry.get("evaluation_criteria") or []),
    }
