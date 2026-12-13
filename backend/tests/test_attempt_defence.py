"""
The defence stage of an employer assessment, driven as routes.
Location: backend/tests/test_attempt_defence.py

Run: python tests/test_attempt_defence.py

Why this file exists
--------------------
The defence machinery -- generating questions from submitted code, grading
the spoken answer against that code -- existed and was reachable from the
practice interview only. The employer assessment flow, which is the one every
real candidate takes, never called either, while the assessment builder, the
AI-assisted starter template and the recruiter panel all told their readers
that it did. There was no test that would have noticed, because every test
exercised the pieces and none exercised the path.

So these drive the real handlers against a real repository. The model calls
are faked, because what is under test is the wiring, not the provider.

The four properties worth protecting
------------------------------------
**No rerolls.** Generation is idempotent. If pressing F5 produced a fresh set
of questions and a fresh clock, the hard question would be one refresh away
from going away.

**No answer key.** `looking_for` says in a sentence what a good answer
contains. It must not reach the candidate through the endpoint that serves
the questions, nor through the attempt row they are entitled to read.

**Walk the plan, not the submission.** A client that posts two answers to a
three-question defence must have the third graded as unanswered. Scoring out
of what arrived would make skipping the hard question the best strategy
available.

**Failure is not guilt.** A provider outage during grading reports "not
graded". Reporting zero would put "could not explain their own code" in front
of a reviewer on the strength of someone else's downtime.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from db import get_repository  # noqa: E402
from models.platform_schemas import PublicUser  # noqa: E402
from services.proctoring_service import attempt_defence as defence  # noqa: E402
from services.proctoring_service import routes as workspace  # noqa: E402
from services.comms_service import routes as comms  # noqa: E402

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


SOLUTION = """def two_sum(nums, target):
    seen = {}
    for i, n in enumerate(nums):
        if target - n in seen:
            return [seen[target - n], i]
        seen[n] = i
    return []
"""

LONGER = SOLUTION + """

def three_sum(nums, target):
    nums.sort()
    out = []
    for i, n in enumerate(nums):
        rest = two_sum(nums[i + 1:], target - n)
        if rest:
            out.append([i] + rest)
    return out
"""


# =============================================================================
# Fakes
# =============================================================================

def fake_generate(code, *, language="python", problem_statement=None, count=3):
    """Scripted questions, one per requested slot."""
    return [
        {
            "question": f"Question {i} about {len(code)} characters of {language}.",
            "focus": "design_choice",
            "looking_for": "THE ANSWER KEY",
            "is_fallback": False,
        }
        for i in range(count)
    ]


class _Dim:
    def __init__(self, dimension, score, evidence=None):
        self.dimension = dimension
        self.dimension_name = dimension
        self.score = score
        self.feedback = ""
        self.evidence = evidence or []


class _Engine:
    def __init__(self, score, grounding, feedback="Reasonable account."):
        self.engine = "technical"
        self.score = score
        self.feedback = feedback
        self.dimensions = [_Dim("relevance", 80.0)]
        if grounding is not None:
            self.dimensions.append(
                _Dim("grounding", grounding, ["Said it used a list; it uses a dict."])
            )


class _Result:
    def __init__(self, score, grounding):
        self._engine = _Engine(score, grounding)

    def engine(self, name):
        return self._engine if name == "technical" else None


def fake_evaluate(**kwargs):
    """Scores driven by the answer, so a test can aim one."""
    answer = kwargs.get("answer_text") or ""
    if "wrong" in answer:
        return _Result(70.0, 20.0)
    return _Result(84.0, 90.0)


# =============================================================================
# Seeding
# =============================================================================

def _seed(*, require_defence=True, answers=None, status="submitted"):
    """An org, an assessment, a submitted attempt, and its candidate."""
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    attempt_id = f"att-{suffix}"
    assessment_id = f"ass-{suffix}"

    if answers is None:
        answers = [
            {"question_id": "q1", "type": "coding", "code": SOLUTION, "language": "python"},
        ]

    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "sections": [{"id": "s1", "title": "Coding", "questions": [
            {"id": "q1", "type": "coding", "prompt": "Two sum."},
            {"id": "q2", "type": "coding", "prompt": "Three sum."},
        ]}],
        "permissions": {
            "allow_ai_assistant": True,
            "require_code_defence": require_defence,
        },
    }))
    asyncio.run(repo.insert("attempts", {
        "id": attempt_id, "org_id": org, "assessment_id": assessment_id,
        "assignment_id": f"asg-{suffix}", "candidate_username": f"dana-{suffix}",
        "candidate_user_id": f"u-{suffix}", "status": status,
        "overall_score": 72, "answers": answers, "proctoring_summary": {},
    }))

    candidate = PublicUser(
        id=f"u-{suffix}", username=f"dana-{suffix}",
        email=f"d{suffix}@example.com", role="candidate", org_id=org,
    )
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return attempt_id, candidate, employer


def _start(attempt_id, user):
    with patch.object(workspace, "generate_defence_questions", fake_generate):
        return asyncio.run(
            workspace.start_defence(workspace.DefenceRequest(attempt_id=attempt_id), user)
        )


def _submit(attempt_id, user, answers):
    payload = workspace.DefenceSubmitRequest(
        attempt_id=attempt_id,
        answers=[workspace.DefenceAnswer(**a) for a in answers],
    )
    with patch.object(workspace, "evaluate_response", fake_evaluate):
        return asyncio.run(workspace.submit_defence(payload, user))


# =============================================================================
# The pure module
# =============================================================================

def test_what_is_worth_defending():
    print("\nPicking what to ask about")

    answers = [
        {"question_id": "m", "type": "mcq", "selected_option_ids": ["a"]},
        {"question_id": "tiny", "type": "coding", "code": "pass"},
        {"question_id": "q1", "type": "coding", "code": SOLUTION},
        {"question_id": "q2", "type": "coding", "code": LONGER},
        {"question_id": "q3", "type": "coding", "code": SOLUTION + "\n# more\n" * 4},
    ]
    picked = defence.defensible_answers(None, answers)

    check("an MCQ is not defensible", all(p["question_id"] != "m" for p in picked))
    check("a two-word answer is not defensible",
          all(p["question_id"] != "tiny" for p in picked))
    # Two, written out rather than read off MAX_DEFENDED_ANSWERS. Asserting
    # against the constant under test passes however the constant moves,
    # which is how a cap that exists to bound model calls and interrogation
    # length quietly stops existing. There are three defensible answers here.
    check("at most two answers are defended, of three on offer",
          len(picked) == 2, str(len(picked)))
    check("the longest submission is defended first",
          picked and picked[0]["question_id"] == "q2",
          picked[0]["question_id"] if picked else "none")

    check("one answer takes every question",
          defence.allocate_questions(1) == [defence.MAX_TOTAL_QUESTIONS])
    check("two answers split with the extra on the longer one",
          defence.allocate_questions(2) == [2, 1], str(defence.allocate_questions(2)))
    check("nothing to defend allocates nothing", defence.allocate_questions(0) == [])
    check("the total never exceeds the cap",
          sum(defence.allocate_questions(2)) == defence.MAX_TOTAL_QUESTIONS)


def test_nothing_to_defend():
    print("\nAn assessment with no code in it")
    plan = defence.build_plan(
        None,
        [{"question_id": "m", "type": "mcq"}],
        generate=fake_generate,
        now_iso="2026-01-01T00:00:00+00:00",
        expires_iso="2026-01-01T00:10:00+00:00",
    )
    check("no plan is built", plan is None, str(plan)[:100])


def test_one_broken_generation_does_not_lose_the_rest():
    print("\nGeneration failing for one answer")

    calls = {"n": 0}

    def flaky(code, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("provider down")
        return fake_generate(code, **kw)

    plan = defence.build_plan(
        None,
        [
            {"question_id": "q2", "type": "coding", "code": LONGER},
            {"question_id": "q1", "type": "coding", "code": SOLUTION},
        ],
        generate=flaky,
        now_iso="2026-01-01T00:00:00+00:00",
        expires_iso="2026-01-01T00:10:00+00:00",
    )
    check("a plan is still built", plan is not None)
    check("the surviving answer is in it",
          plan and len(plan["items"]) == 1 and plan["items"][0]["question_id"] == "q1",
          str(plan)[:140] if plan else "none")


def test_the_answer_key_never_reaches_the_candidate():
    print("\nKeeping looking_for on the reviewer's side")

    plan = defence.build_plan(
        None,
        [{"question_id": "q1", "type": "coding", "code": SOLUTION}],
        generate=fake_generate,
        now_iso="2026-01-01T00:00:00+00:00",
        expires_iso="2026-01-01T00:10:00+00:00",
    )
    public = defence.public_questions(plan)
    check("questions are served", len(public) == defence.MAX_TOTAL_QUESTIONS, str(len(public)))
    check("no looking_for is served",
          all("looking_for" not in q for q in public), str(public)[:160])
    check("no code is echoed back", all("code" not in q for q in public))
    check("the stored plan keeps it",
          plan["items"][0]["questions"][0]["looking_for"] == "THE ANSWER KEY")

    redacted = defence.redact_for_candidate({"id": "a", "defence": plan})
    check("the attempt row is redacted too",
          all("looking_for" not in q
              for item in redacted["defence"]["items"]
              for q in item["questions"]),
          str(redacted)[:160])
    check("redacting an attempt with no defence is a no-op",
          defence.redact_for_candidate({"id": "a"}) == {"id": "a"})


def test_grading_walks_the_plan():
    print("\nGrading what was asked, not what arrived")

    plan = defence.build_plan(
        None,
        [{"question_id": "q1", "type": "coding", "code": SOLUTION}],
        generate=fake_generate,
        now_iso="2026-01-01T00:00:00+00:00",
        expires_iso="2026-01-01T00:10:00+00:00",
    )

    def evaluate(**kw):
        return 90.0, 95.0, "Good.", []

    # One answer posted for a three-question defence.
    graded = defence.grade_plan(
        plan,
        [{"item": 0, "index": 0, "answer": "It keeps a dict of seen values.", "channel": "typed"}],
        evaluate=evaluate,
        now_iso="2026-01-01T00:05:00+00:00",
    )
    check("every asked question is in the results",
          graded["asked"] == defence.MAX_TOTAL_QUESTIONS, str(graded["asked"]))
    check("only the answered one counts as answered",
          graded["answered"] == 1, str(graded["answered"]))
    check("the unanswered ones score zero rather than vanishing",
          graded["defence_score"] == round(90.0 / 3, 1), str(graded["defence_score"]))
    check("grounding averages only what was explained",
          graded["grounding_score"] == 95.0, str(graded["grounding_score"]))
    check("the answer text is kept for the reviewer",
          graded["results"][0]["answer"].startswith("It keeps a dict"),
          str(graded["results"][0])[:140])
    check("how it was captured is recorded",
          graded["results"][0]["channel"] == "typed")
    check("an unanswered question is labelled, not scored",
          graded["results"][1]["answered"] is False
          and graded["results"][1]["technical"] is None,
          str(graded["results"][1])[:140])


def test_a_grading_outage_is_not_a_zero():
    print("\nA provider outage during grading")

    plan = defence.build_plan(
        None,
        [{"question_id": "q1", "type": "coding", "code": SOLUTION}],
        generate=fake_generate,
        now_iso="2026-01-01T00:00:00+00:00",
        expires_iso="2026-01-01T00:10:00+00:00",
    )

    def broken(**kw):
        raise RuntimeError("provider down")

    graded = defence.grade_plan(
        plan,
        [{"item": 0, "index": i, "answer": "A real answer about the dict.", "channel": "spoken"}
         for i in range(3)],
        evaluate=broken,
        now_iso="2026-01-01T00:05:00+00:00",
    )
    check("the answers are still recorded as answered",
          graded["answered"] == 3, str(graded["answered"]))
    check("nothing is scored", all(r["technical"] is None for r in graded["results"]))
    # The assertion this test exists for. A first pass averaged over every
    # question asked, which turned three ungraded answers into 0.0/100 and
    # handed a reviewer "could not explain their own code" on the strength
    # of somebody else's downtime.
    check("the aggregate is absent, not zero",
          graded["defence_score"] is None, str(graded["defence_score"]))
    check("the answers survive for a human to read",
          all(r["answer"] for r in graded["results"]))


def test_the_panel_distinguishes_silence_from_refusal():
    print("\nFive states, kept apart")

    perms_on = {"require_code_defence": True}
    perms_off = {"require_code_defence": False}

    check("an assessment that never asked reports not_required",
          defence.summarise({}, perms_off)["status"] == "not_required")
    check("asked and unfinished reports pending",
          defence.summarise({}, perms_on)["status"] == "pending")
    check("declining reports skipped",
          defence.summarise({"defence": {"status": "skipped"}}, perms_on)["status"] == "skipped")
    check("nothing to ask about reports not_applicable",
          defence.summarise(
              {"defence": {"status": "not_applicable"}}, perms_on
          )["status"] == "not_applicable")

    done = defence.summarise(
        {"defence": {"status": "completed", "defence_score": 70.0,
                     "grounding_score": 30.0, "asked": 3, "answered": 3}},
        perms_on,
    )
    check("a completed defence reports its score", done["defence_score"] == 70.0)
    check("a low grounding score is flagged for a human",
          done["grounding_concern"] is True)
    check("a high one is not",
          defence.summarise(
              {"defence": {"status": "completed", "grounding_score": 85.0}}, perms_on
          )["grounding_concern"] is False)


# =============================================================================
# The routes
# =============================================================================

def test_defence_only_after_submit():
    print("\nWhen the defence may be run")

    attempt_id, candidate, _ = _seed(status="started")
    try:
        _start(attempt_id, candidate)
        check("an unsubmitted attempt cannot be defended", False, "no error raised")
    except HTTPException as exc:
        check("an unsubmitted attempt cannot be defended", exc.status_code == 409,
              f"{exc.status_code}: {exc.detail}")

    attempt_id, candidate, _ = _seed(require_defence=False)
    try:
        _start(attempt_id, candidate)
        check("an assessment that did not ask refuses", False, "no error raised")
    except HTTPException as exc:
        check("an assessment that did not ask refuses", exc.status_code == 409,
              f"{exc.status_code}: {exc.detail}")


def test_an_employer_cannot_defend_for_somebody():
    print("\nWho may answer")

    attempt_id, _, employer = _seed()
    try:
        _start(attempt_id, employer)
        check("an employer cannot start a candidate's defence", False, "no error raised")
    except HTTPException as exc:
        check("an employer cannot start a candidate's defence", exc.status_code == 403,
              f"{exc.status_code}: {exc.detail}")


def test_refreshing_is_not_a_reroll():
    print("\nIdempotent generation")

    attempt_id, candidate, _ = _seed()
    first = _start(attempt_id, candidate)
    second = _start(attempt_id, candidate)

    check("questions are returned", len(first["questions"]) == 3, str(len(first["questions"])))
    check("a reload returns the same questions",
          [q["question"] for q in first["questions"]]
          == [q["question"] for q in second["questions"]])
    check("and the same deadline", first["expires_at"] == second["expires_at"])
    check("the served questions carry no answer key",
          all("looking_for" not in q for q in first["questions"]))


def test_the_candidate_cannot_read_the_answer_key_off_the_attempt():
    print("\nThe other door into looking_for")

    attempt_id, candidate, employer = _seed()
    _start(attempt_id, candidate)

    seen = asyncio.run(workspace.get_attempt(attempt_id, candidate))
    blob = str(seen)
    check("the candidate's attempt has no looking_for",
          "THE ANSWER KEY" not in blob, blob[:200])

    # The reviewer is the one it was written for, and they still get it.
    employer_view = asyncio.run(workspace.get_attempt(attempt_id, employer))
    check("the employer still sees it", "THE ANSWER KEY" in str(employer_view))


def test_a_defence_is_graded_once():
    print("\nGrading, and not twice")

    attempt_id, candidate, _ = _seed()
    _start(attempt_id, candidate)

    outcome = _submit(attempt_id, candidate, [
        {"item": 0, "index": 0, "answer": "It keeps a dict of values it has seen.",
         "channel": "spoken"},
        {"item": 0, "index": 1, "answer": "It is wrong about the list it uses.",
         "channel": "typed"},
    ])

    check("a score comes back", outcome["defence_score"] is not None, str(outcome)[:160])
    check("two of three were answered", outcome["answered"] == 2, str(outcome["answered"]))
    check("the candidate's view carries no answer key",
          "THE ANSWER KEY" not in str(outcome), str(outcome)[:200])
    check("the candidate is told what their explanation got wrong",
          any(r["contradictions"] for r in outcome["results"]), str(outcome["results"])[:200])

    try:
        _submit(attempt_id, candidate, [])
        check("it cannot be graded twice", False, "no error raised")
    except HTTPException as exc:
        check("it cannot be graded twice", exc.status_code == 409,
              f"{exc.status_code}: {exc.detail}")


def test_skipping_is_recorded_as_a_choice():
    print("\nDeclining")

    attempt_id, candidate, employer = _seed()
    _start(attempt_id, candidate)
    result = asyncio.run(
        workspace.skip_defence(workspace.DefenceRequest(attempt_id=attempt_id), candidate)
    )
    check("the skip is acknowledged", result["status"] == "skipped", str(result))

    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("the panel sees a refusal, not silence",
          detail["defence"]["status"] == "skipped", str(detail["defence"])[:160])


def test_the_panel_reads_the_defence():
    print("\nWhat the reviewer gets")

    attempt_id, candidate, employer = _seed()
    _start(attempt_id, candidate)
    _submit(attempt_id, candidate, [
        {"item": 0, "index": i, "answer": "It is wrong about everything it uses.",
         "channel": "spoken"}
        for i in range(3)
    ])

    rows = asyncio.run(comms.list_candidates(None, employer))
    row = next((r for r in rows if r["attempt_id"] == attempt_id), None)
    check("the attempt is in the list", row is not None)
    check("the list carries a defence score",
          row and row["defence"]["defence_score"] is not None, str(row)[:200] if row else "")
    check("a low grounding score is flagged in the list",
          row and row["defence"]["grounding_concern"] is True,
          str(row["defence"]) if row else "")

    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("the drawer carries the answers themselves",
          all(r.get("answer") for r in detail["defence"]["results"]),
          str(detail["defence"])[:200])
    check("and what a good answer looked for",
          all(r.get("looking_for") for r in detail["defence"]["results"]))


def test_an_assessment_that_never_asked_reports_nothing():
    print("\nNot asked is not a dash that looks like a pass")

    attempt_id, _, employer = _seed(require_defence=False)
    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("required is false", detail["defence"]["required"] is False, str(detail["defence"])[:160])
    check("the status says so", detail["defence"]["status"] == "not_required")


def test_nothing_substantial_to_defend():
    print("\nA submitted attempt with no real code in it")

    attempt_id, candidate, employer = _seed(
        answers=[{"question_id": "q1", "type": "coding", "code": "pass"}]
    )
    res = _start(attempt_id, candidate)
    check("the stage reports nothing to defend",
          res["status"] == "not_applicable", str(res)[:160])
    check("and asks nothing", res["questions"] == [])

    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("the panel does not leave it pending forever",
          detail["defence"]["status"] == "not_applicable", str(detail["defence"])[:160])


def test_a_late_defence_is_graded_and_flagged():
    print("\nOverrunning the defence window")

    attempt_id, candidate, employer = _seed()
    _start(attempt_id, candidate)

    # Wind the window back rather than waiting ten minutes for it.
    repo = get_repository()
    stored = asyncio.run(repo.get("attempts", attempt_id))
    stored["defence"]["expires_at"] = "2020-01-01T00:00:00+00:00"
    asyncio.run(repo.update("attempts", attempt_id, {"defence": stored["defence"]}))

    outcome = _submit(attempt_id, candidate, [
        {"item": 0, "index": 0, "answer": "A late but real explanation of the dict.",
         "channel": "typed"},
    ])
    check("the work is graded rather than discarded",
          outcome["defence_score"] is not None, str(outcome)[:160])
    check("and the overrun is reported", outcome["late"] is True, str(outcome)[:160])

    detail = asyncio.run(comms.candidate_detail(attempt_id, employer))
    check("the reviewer sees the overrun", detail["defence"]["late"] is True)


def test_submitting_without_starting():
    print("\nSubmitting a defence nobody asked for")

    attempt_id, candidate, _ = _seed()
    try:
        _submit(attempt_id, candidate, [{"item": 0, "index": 0, "answer": "Anything at all."}])
        check("a defence that was never started refuses", False, "no error raised")
    except HTTPException as exc:
        check("a defence that was never started refuses", exc.status_code == 409,
              f"{exc.status_code}: {exc.detail}")


if __name__ == "__main__":
    print("=" * 62)
    print("DEFENCE STAGE -- employer assessments")
    print("=" * 62)

    test_what_is_worth_defending()
    test_nothing_to_defend()
    test_one_broken_generation_does_not_lose_the_rest()
    test_the_answer_key_never_reaches_the_candidate()
    test_grading_walks_the_plan()
    test_a_grading_outage_is_not_a_zero()
    test_the_panel_distinguishes_silence_from_refusal()

    test_defence_only_after_submit()
    test_an_employer_cannot_defend_for_somebody()
    test_refreshing_is_not_a_reroll()
    test_the_candidate_cannot_read_the_answer_key_off_the_attempt()
    test_a_defence_is_graded_once()
    test_skipping_is_recorded_as_a_choice()
    test_the_panel_reads_the_defence()
    test_an_assessment_that_never_asked_reports_nothing()
    test_nothing_substantial_to_defend()
    test_a_late_defence_is_graded_and_flagged()
    test_submitting_without_starting()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
