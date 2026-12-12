"""
The defence stage of an employer assessment.
Location: backend/services/proctoring_service/attempt_defence.py

What this is for
----------------
The product's claim is that permitting an agent and then asking the candidate
to account for what it wrote is a *measurement*. Attribution answers the first
half -- how much of the final code came from the agent. This module is the
second half, and without it the platform reports AI usage like everybody else
and judges nothing.

The machinery already existed and was reachable from one place only. The
practice interview (InterviewRoom) generates defence questions and grades the
answers; the employer assessment flow -- the one every real candidate takes --
never called either, while the assessment builder, the AI-assisted starter
template and the recruiter panel all told their readers that it did. This
wires the existing pieces into the attempt lifecycle. Nothing here re-implements
generation or grading: `question_service.defence` writes the questions and
`evaluation_service.rubric_scorer` grades them against the submitted code,
exactly as they do for the practice flow.

Where it sits in the attempt
----------------------------
After submit, not before. Three reasons, in order of how much they would hurt
to get wrong:

1. The questions are generated FROM the submitted code. Before submit there is
   no final code to generate from, only a draft that is still moving.
2. The coding deadline is the dangerous one -- it decides whether work is
   scored at all. Putting an LLM round-trip inside that window means a slow
   provider can eat a candidate's remaining time.
3. If the defence breaks, the assessment is already scored and stored. A
   failure here costs the defence, not the attempt.

The cost is that a candidate can close the tab and skip it. That is visible
rather than silent: the panel distinguishes "not asked", "skipped" and
"pending" from a score, and the candidate is told, on the button, that the
employer sees a skip.

Its own window
--------------
The defence gets its own short deadline, started when the questions are
generated. Without one the "cannot be prepared for" property dies the moment
the questions are on screen -- you would have as long as you liked to go and
ask an assistant to explain the code back to you, which is precisely the
behaviour this is supposed to detect. A late submission is graded anyway and
flagged `late`, for the same reason a late assessment submission is scored
rather than discarded: throwing away the work punishes the overrun far past
what the overrun is worth.

What this deliberately does not do
----------------------------------
It does not feed the integrity score. A low grounding score means the
candidate did not describe the code in front of them, and the innocent
explanations for that are numerous and ordinary -- nerves, a second language,
a bad microphone, a transcript full of homophones. Cross-submission similarity
earns its place in that score because near-identical files have few innocent
readings; "they explained it badly" has many. Competence and integrity are
reported side by side in the panel and left to the reviewer to combine, which
is the one place a human judgement belongs.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)


# =============================================================================
# Limits
# =============================================================================

#: Coding answers that get defended, most substantial first.
#:
#: Two, not all of them. Every defended answer is one generation call plus a
#: grading call per question, and the candidate is sitting watching a spinner
#: for all of them. Defending the two largest submissions covers the work
#: worth asking about; a six-question assessment would otherwise mean a
#: fifteen-minute interrogation and twenty model calls.
MAX_DEFENDED_ANSWERS = 2

#: Questions across the whole defence, however many answers are defended.
#: Three is the practice flow's number and the reasoning carries: enough for a
#: design choice, an edge case and a cost argument, and not an interrogation.
MAX_TOTAL_QUESTIONS = 3

#: Code shorter than this has nothing in it to ask about. A two-line answer
#: produces questions the generator has to invent context for, and those are
#: the generic ones the generator is built to avoid.
MIN_CODE_CHARS = 40

#: Below this an "answer" is not one. Scored the same as unanswered (zero),
#: but labelled differently, because "left blank" and "said nothing useful"
#: read differently to a reviewer even when they score alike.
MIN_ANSWER_CHARS = 10

#: Bound on one stored answer. The grader truncates at 8000 itself; this stops
#: a client posting a megabyte into the attempt row on the way there.
MAX_ANSWER_CHARS = 10_000

#: How long the candidate has once the questions are on screen.
#:
#: Ten minutes for up to three questions is generous for someone explaining
#: their own code and short enough that going to find an assistant, pasting
#: the code and reading the reply back costs more than it buys. It is not a
#: security control -- nothing here can be -- it is what keeps the exercise
#: measuring recall of their own work rather than research.
DEFENCE_WINDOW_SECONDS = 600

#: A grounding score below this is called out in the panel. Same number as the
#: grader's own gate, deliberately: two different definitions of "did not
#: describe this code" would be worse than one.
GROUNDING_CONCERN = 60.0


# =============================================================================
# Is a defence wanted, and is there anything to defend?
# =============================================================================

def defence_required(permissions: Optional[dict]) -> bool:
    """Does this assessment ask its candidates to defend their code?

    An explicit permission rather than "whenever the assistant is on". The
    author is choosing what the assessment measures and the two choices are
    separable: a classic unaided screen can still ask someone to account for
    what they wrote, and an assistant-permitted screen could in principle skip
    it. The builder turns this on with the assistant because that is the
    pairing the product is about, but it turns on a flag the author can see
    and switch off, rather than a behaviour hidden inside another toggle.
    """
    return bool((permissions or {}).get("require_code_defence"))


def _prompt_for(assessment: Optional[dict], question_id: str) -> Optional[str]:
    """The problem statement a coding answer was written against."""
    for section in (assessment or {}).get("sections") or []:
        for question in section.get("questions") or []:
            if question.get("id") == question_id:
                return question.get("prompt")
    return None


def defensible_answers(
    assessment: Optional[dict], answers: Sequence[dict]
) -> List[Dict[str, Any]]:
    """The coding answers worth asking about, most substantial first.

    Ordered by length because the longest submission is the one most likely to
    have been produced rather than written, and because when only some answers
    can be defended it should be the ones with the most in them.
    """
    items: List[Dict[str, Any]] = []
    for answer in answers or []:
        if not isinstance(answer, dict):
            continue
        if answer.get("type") != "coding":
            continue
        code = (answer.get("code") or "").strip()
        if len(code) < MIN_CODE_CHARS:
            continue
        items.append(
            {
                "question_id": answer.get("question_id"),
                "code": code,
                "language": answer.get("language") or "python",
                "prompt": _prompt_for(assessment, answer.get("question_id")),
            }
        )
    items.sort(key=lambda i: len(i["code"]), reverse=True)
    return items[:MAX_DEFENDED_ANSWERS]


def allocate_questions(count: int) -> List[int]:
    """How many questions each defended answer gets, totalling MAX_TOTAL.

    One answer takes all three. Two answers split 2/1 rather than 1/1 -- the
    list arrives sorted longest-first, so the extra question lands on the
    submission with more in it to ask about.
    """
    if count <= 0:
        return []
    count = min(count, MAX_DEFENDED_ANSWERS)
    base, extra = divmod(MAX_TOTAL_QUESTIONS, count)
    return [base + (1 if i < extra else 0) for i in range(count)]


# =============================================================================
# Building the plan
# =============================================================================

def build_plan(
    assessment: Optional[dict],
    answers: Sequence[dict],
    *,
    generate,
    now_iso: str,
    expires_iso: str,
) -> Optional[Dict[str, Any]]:
    """Generate the questions for one attempt, or None if there is nothing
    to defend.

    `generate` is injected rather than imported so that the route owns the
    concurrency gate the model call has to run inside, and so this stays
    testable without a provider.
    """
    items = defensible_answers(assessment, answers)
    if not items:
        return None

    plan_items: List[Dict[str, Any]] = []
    for item, want in zip(items, allocate_questions(len(items))):
        try:
            questions = generate(
                item["code"],
                language=item["language"],
                problem_statement=item["prompt"],
                count=want,
            )
        except Exception:  # noqa: BLE001
            # generate_defence_questions never raises by contract, but it is
            # called across a service boundary and a candidate is waiting. An
            # item with no questions is dropped rather than failing the whole
            # defence, because two questions about one answer is a better
            # outcome than none about either.
            logger.exception("Defence generation failed for question %s", item["question_id"])
            continue
        if not questions:
            continue
        plan_items.append(
            {
                "question_id": item["question_id"],
                "language": item["language"],
                # The code is stored on the plan, not re-read from the answers
                # at grading time. The grader must see exactly what the
                # questions were written about: an attempt row edited between
                # the two would otherwise grade an explanation against code
                # nobody was asked about.
                "code": item["code"],
                "prompt": item["prompt"],
                "questions": questions,
            }
        )

    if not plan_items:
        return None

    return {
        "status": "pending",
        "generated_at": now_iso,
        "expires_at": expires_iso,
        "items": plan_items,
        "used_fallback_questions": any(
            q.get("is_fallback")
            for item in plan_items
            for q in item["questions"]
        ),
    }


def public_questions(plan: Optional[dict]) -> List[Dict[str, Any]]:
    """The questions as the candidate may see them.

    `looking_for` is stripped. It is written for the grader and the reviewer
    and it says, in a sentence, what a good answer contains -- handing it to
    the candidate alongside the question turns the exercise into reading
    comprehension. The code is stripped too: they have it, and echoing it back
    into the defence screen invites copying it into the answer box.
    """
    out: List[Dict[str, Any]] = []
    for item_index, item in enumerate(plan.get("items") or [] if plan else []):
        for index, question in enumerate(item.get("questions") or []):
            out.append(
                {
                    "item": item_index,
                    "index": index,
                    "question_id": item.get("question_id"),
                    "question": question.get("question"),
                    "focus": question.get("focus"),
                    "is_fallback": bool(question.get("is_fallback")),
                }
            )
    return out


def redact_for_candidate(attempt: dict) -> dict:
    """An attempt row with the defence answer key taken out.

    The candidate owns this attempt and may read it, and the raw row carries
    `looking_for` for every question. Mid-defence that is the answer key; the
    endpoint that serves the questions strips it, and this closes the other
    door into the same field. Stripped unconditionally rather than only while
    pending: afterwards the candidate's feedback comes from the grader, which
    is written to be read by them, and one rule is easier to keep right than
    two.
    """
    defence = attempt.get("defence")
    if not isinstance(defence, dict) or not defence.get("items"):
        return attempt
    clean_items = []
    for item in defence["items"]:
        clean_items.append(
            {
                **item,
                "questions": [
                    {k: v for k, v in q.items() if k != "looking_for"}
                    for q in item.get("questions") or []
                ],
            }
        )
    return {**attempt, "defence": {**defence, "items": clean_items}}


# =============================================================================
# Grading
# =============================================================================

def _lookup(plan: dict, item_index: int, index: int) -> Optional[Dict[str, Any]]:
    items = plan.get("items") or []
    if not (0 <= item_index < len(items)):
        return None
    questions = items[item_index].get("questions") or []
    if not (0 <= index < len(questions)):
        return None
    return {"item": items[item_index], "question": questions[index]}


def grade_plan(
    plan: dict,
    submitted: Sequence[dict],
    *,
    evaluate,
    now_iso: str,
    late: bool = False,
) -> Dict[str, Any]:
    """Grade every question in the plan and summarise the result.

    `evaluate(question_text, answer_text, code, language)` is injected, for
    the same reasons `generate` is in build_plan.

    Walks the PLAN, not the submission. A client that posts two answers to a
    three-question defence gets the third graded as unanswered rather than
    silently scored out of two -- which would make skipping the hard question
    the best strategy available.
    """
    answers_by_key = {}
    for raw in submitted or []:
        if not isinstance(raw, dict):
            continue
        key = (raw.get("item"), raw.get("index"))
        answers_by_key[key] = raw

    results: List[Dict[str, Any]] = []
    technical_scores: List[float] = []
    grounding_scores: List[float] = []
    answered = 0

    for item_index, item in enumerate(plan.get("items") or []):
        for index, question in enumerate(item.get("questions") or []):
            raw = answers_by_key.get((item_index, index)) or {}
            text = str(raw.get("answer") or "").strip()[:MAX_ANSWER_CHARS]
            channel = raw.get("channel") if raw.get("channel") in ("spoken", "typed") else None

            if len(text) < MIN_ANSWER_CHARS:
                results.append(
                    {
                        "item": item_index,
                        "index": index,
                        "question": question.get("question"),
                        "focus": question.get("focus"),
                        "looking_for": question.get("looking_for"),
                        "answered": False,
                        "answer": "",
                        "channel": channel,
                        "technical": None,
                        "grounding": None,
                        "feedback": "No answer was given.",
                        "contradictions": [],
                    }
                )
                # Unanswered scores zero on the technical axis -- see the
                # aggregate below for why that is not the same as being
                # excluded -- and contributes nothing to grounding, which is
                # undefined with no explanation to ground.
                technical_scores.append(0.0)
                continue

            answered += 1
            try:
                technical, grounding, feedback, contradictions = evaluate(
                    question_text=question.get("question") or "",
                    answer_text=text,
                    code=item.get("code") or "",
                    language=item.get("language") or "python",
                )
            except Exception:  # noqa: BLE001
                # A grading failure is reported as ungraded, not as zero. A
                # provider outage must never read as "could not explain their
                # own code" in front of a reviewer.
                logger.exception(
                    "Defence grading failed for item %s question %s", item_index, index
                )
                results.append(
                    {
                        "item": item_index,
                        "index": index,
                        "question": question.get("question"),
                        "focus": question.get("focus"),
                        "looking_for": question.get("looking_for"),
                        "answered": True,
                        # Kept even when grading failed. The reviewer can
                        # read it themselves, which is the whole fallback
                        # when the grader is down.
                        "answer": text,
                        "channel": channel,
                        "technical": None,
                        "grounding": None,
                        "feedback": "This answer could not be graded.",
                        "contradictions": [],
                        "error": True,
                    }
                )
                continue

            if technical is not None:
                technical_scores.append(float(technical))
            if grounding is not None:
                grounding_scores.append(float(grounding))

            results.append(
                {
                    "item": item_index,
                    "index": index,
                    "question": question.get("question"),
                    "focus": question.get("focus"),
                    # What a good answer contains. Travels with the result so
                    # a reviewer reading a 40/100 can see what it was marked
                    # against; the candidate's own view of this same record
                    # drops it, because it is the answer key.
                    "looking_for": question.get("looking_for"),
                    "answered": True,
                    # What they actually said. A grounding score with nothing
                    # under it is an accusation a reviewer cannot check.
                    "answer": text,
                    "channel": channel,
                    "technical": technical,
                    "grounding": grounding,
                    "feedback": feedback,
                    "contradictions": list(contradictions or [])[:3],
                }
            )

    asked = len(results)

    return {
        **plan,
        "status": "completed",
        "completed_at": now_iso,
        "late": bool(late),
        "results": results,
        "asked": asked,
        "answered": answered,
        # Averaged over every question that produced a number, where an
        # unanswered question produces a zero and a question the grader could
        # not reach produces nothing at all.
        #
        # Both halves of that matter. Excluding blanks would make answering
        # only the easy question the highest-scoring strategy available --
        # "how well did they account for this code" has an answer when they
        # say nothing, and it is not "no data". But a provider outage is not
        # a candidate's silence: counting an ungraded answer as zero would
        # print "could not explain their own code" in front of a reviewer on
        # the strength of somebody else's downtime. When nothing could be
        # graded at all there is no score, and the panel says so.
        "defence_score": (
            round(sum(technical_scores) / len(technical_scores), 1)
            if technical_scores
            else None
        ),
        # Averaged over the questions they ANSWERED. Asymmetric with the line
        # above on purpose: grounding asks whether an explanation described
        # this code, and there is no such thing as an unspoken explanation
        # that described it wrongly.
        "grounding_score": (
            round(sum(grounding_scores) / len(grounding_scores), 1)
            if grounding_scores
            else None
        ),
    }


def mark_skipped(plan: dict, *, now_iso: str) -> Dict[str, Any]:
    """Record that the candidate chose not to defend their code."""
    return {
        **plan,
        "status": "skipped",
        "completed_at": now_iso,
        "results": [],
        "asked": sum(len(i.get("questions") or []) for i in plan.get("items") or []),
        "answered": 0,
        "defence_score": None,
        "grounding_score": None,
    }


# =============================================================================
# The reviewer's view
# =============================================================================

def summarise(attempt: Optional[dict], permissions: Optional[dict]) -> Dict[str, Any]:
    """What the recruiter panel shows for one attempt.

    Four states, and they are not interchangeable. `required=False` means the
    assessment never asked -- the column is blank because there is nothing to
    report, not because the candidate failed to do something. "Pending" means
    they were asked and have not finished; "skipped" means they declined;
    a score means they answered. A panel that collapsed any of these into a
    dash would be inviting a reviewer to read silence as a result.
    """
    required = defence_required(permissions)
    defence = (attempt or {}).get("defence")
    if not isinstance(defence, dict):
        defence = None

    status = (defence or {}).get("status") or ("pending" if required else "not_required")
    if not required and not defence:
        status = "not_required"

    grounding = (defence or {}).get("grounding_score")
    return {
        "required": required,
        "status": status,
        "defence_score": (defence or {}).get("defence_score"),
        "grounding_score": grounding,
        "asked": (defence or {}).get("asked") or 0,
        "answered": (defence or {}).get("answered") or 0,
        "late": bool((defence or {}).get("late")),
        "used_fallback_questions": bool((defence or {}).get("used_fallback_questions")),
        # The reviewer-facing judgement this module is willing to make. Not an
        # integrity flag and not part of any score: a sentence saying the
        # explanation did not match the code, which a human can check against
        # the transcript printed underneath it.
        "grounding_concern": (
            grounding is not None and grounding < GROUNDING_CONCERN
        ),
    }
