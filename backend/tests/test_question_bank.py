"""
The question bank: a reusable library instead of a copy inside each assessment.
Location: backend/tests/test_question_bank.py

Run: python tests/test_question_bank.py

Why this file exists
--------------------
Questions only ever existed INSIDE an assessment. The one way to reuse
anything was `save-as-template`, which copies a whole assessment -- so
borrowing one good coding question meant taking its proctoring settings, its
other four questions and its title along with it. An author who wrote a
well-calibrated question had nowhere to put it.

The properties worth protecting
-------------------------------
**A copy is a copy.** Adding a bank question to an assessment takes a
snapshot with a fresh id. Editing the bank entry afterwards must not reach
back into an assessment already sent to candidates.

**The library is never empty.** Built-ins live in code, like the starter
templates, because a bank that starts empty is one nobody opens twice. They
cannot be deleted, because an org that deleted one would see a different
library from every other org for no reason it chose.

**Difficulty is what the author said.** Never inferred, None when nobody
said. A label guessed from prompt length is a confident claim over no
evidence, and a difficulty filter is only worth having if the labels mean
something.

**Filters narrow.** Two tags means a question with both. A search that
widens as you add terms gets less useful the more you tell it.

**The tag list does not shrink as you filter.** It is drawn from the whole
bank, so it can be used to widen a search that has gone too narrow rather
than only to confirm the one you already made.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from db import get_repository  # noqa: E402
from models.platform_schemas import PublicUser, QuestionType  # noqa: E402
from services.assessment_service import question_bank as bank  # noqa: E402
from services.assessment_service import routes as assessments  # noqa: E402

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


def entry(**kw):
    base = {
        "id": "e1", "title": "Two sum", "difficulty": "easy",
        "tags": ["arrays", "python"], "type": "coding", "prompt": "Add two numbers.",
        "skill_tags": ["hash maps"],
    }
    base.update(kw)
    return base


# =============================================================================
# The pure module
# =============================================================================

def test_the_library_is_never_empty():
    builtins = bank.builtins_for("org-1")
    check("there are built-in questions", len(builtins) >= 3, str(len(builtins)))
    check("each is stamped with the org so it validates like a row",
          all(b["org_id"] == "org-1" for b in builtins))
    check("and marked built-in, which is the one thing a client must know",
          all(b["built_in"] for b in builtins))
    check("they sort above an org's own", 
          all(b["created_at"] == "1970-01-01T00:00:00Z" for b in builtins))
    # More than one question type, so the bank is not silently a coding bank.
    kinds = {b["type"] for b in builtins}
    check("more than one kind of question ships", len(kinds) >= 3, str(kinds))


def test_a_builtin_is_recognisable_by_its_id():
    check("a built-in id is recognised",
          bank.is_builtin(bank.BUILTINS[0]["id"]) is True)
    check("a uuid is not", bank.is_builtin(str(uuid.uuid4())) is False)
    check("and neither is nothing", bank.is_builtin(None) is False)


def test_difficulty_is_what_the_author_said():
    check("a known label survives", bank.clean_difficulty("Hard") == "hard")
    check("an unknown label is dropped rather than kept",
          bank.clean_difficulty("brutal") is None)
    check("nothing said means nothing claimed", bank.clean_difficulty(None) is None)
    check("and so does a blank", bank.clean_difficulty("  ") is None)


def test_tags_are_folded_and_deduplicated():
    tags = bank.clean_tags([" Python ", "python", "ARRAYS", "", None, "arrays"])
    # A bank where "Arrays" and "arrays" are different tags is one where half
    # your questions are invisible to the filter you just typed.
    check("tags are lowercased and de-duplicated", tags == ["python", "arrays"],
          str(tags))
    check("the author's first tag stays first", tags[0] == "python", str(tags))
    check("a non-list is not a tag list", bank.clean_tags("python") == [])
    check("the count is capped",
          len(bank.clean_tags([f"t{i}" for i in range(50)])) == bank.MAX_TAGS)


# =============================================================================
# Filtering
# =============================================================================

def test_tags_are_anded_not_ored():
    both = entry(tags=["python", "sorting"])
    one = entry(tags=["python"])
    check("a question with both tags matches",
          bank.matches(both, tags=["python", "sorting"]) is True)
    # A search that widens as you add terms gets less useful the more you
    # tell it.
    check("a question with only one does not",
          bank.matches(one, tags=["python", "sorting"]) is False)
    check("case does not matter", bank.matches(one, tags=["PYTHON"]) is True)


def test_the_text_search_reaches_more_than_the_title():
    e = entry(title="Two sum", prompt="Return the indices.", tags=["arrays"],
              skill_tags=["hash maps"])
    check("the title is searched", bank.matches(e, query="two") is True)
    check("the prompt is searched", bank.matches(e, query="indices") is True)
    check("the tags are searched", bank.matches(e, query="arrays") is True)
    check("the skill tags are searched", bank.matches(e, query="hash") is True)
    check("something absent does not match", bank.matches(e, query="graph") is False)
    check("an empty query matches everything", bank.matches(e, query="  ") is True)


def test_difficulty_and_type_filter():
    e = entry(difficulty="easy", type="coding")
    check("the matching difficulty passes", bank.matches(e, difficulty="easy") is True)
    check("another difficulty does not", bank.matches(e, difficulty="hard") is False)
    check("the matching type passes", bank.matches(e, qtype="coding") is True)
    check("another type does not", bank.matches(e, qtype="mcq") is False)
    check("no filter at all passes", bank.matches(e) is True)


def test_an_unlabelled_question_is_not_swept_into_a_difficulty():
    e = entry(difficulty=None)
    check("an unlabelled question matches no difficulty filter",
          bank.matches(e, difficulty="easy") is False)
    check("but is still found without one", bank.matches(e) is True)


def test_the_tag_list_counts_the_whole_bank():
    # The tied tags are deliberately inserted in REVERSE alphabetical order.
    # Python's sort is stable, so a tiebreak-free sort would return them in
    # insertion order -- and a fixture that happened to insert them
    # alphabetically would pass either way and prove nothing.
    counts = bank.all_tags([
        entry(tags=["python", "zebra"]),
        entry(tags=["python"]),
        entry(tags=["alpha"]),
    ])
    by_tag = {c["tag"]: c["count"] for c in counts}
    check("every tag is listed", set(by_tag) == {"python", "zebra", "alpha"},
          str(by_tag))
    check("with how many questions carry it", by_tag["python"] == 2, str(by_tag))
    check("commonest first", counts[0]["tag"] == "python", str(counts))
    # Ties sort alphabetically, so two reports of the same bank agree.
    check("ties are ordered predictably",
          [c["tag"] for c in counts[1:]] == ["alpha", "zebra"], str(counts))


# =============================================================================
# Copying into an assessment
# =============================================================================

def test_a_copy_leaves_the_banks_own_fields_behind():
    question = bank.to_question(entry(), question_id="q-new")
    check("the question gets the id it was given", question["id"] == "q-new")
    check("the prompt comes across", question["prompt"] == "Add two numbers.")
    # Title, tags and difficulty are how an author FINDS a question, not part
    # of what a candidate is asked.
    for field in ("title", "tags", "difficulty", "built_in", "org_id"):
        check(f"the bank's {field} is not in the question", field not in question,
              str(question.keys()))


def test_a_copy_does_not_share_its_lists():
    source = entry(skill_tags=["python"], evaluation_criteria=["correctness"])
    question = bank.to_question(source, question_id="q-new")
    question["skill_tags"].append("mutated")
    question["evaluation_criteria"].append("mutated")
    check("editing the copy's skill tags does not reach the bank entry",
          source["skill_tags"] == ["python"], str(source["skill_tags"]))
    check("nor its criteria",
          source["evaluation_criteria"] == ["correctness"],
          str(source["evaluation_criteria"]))


# =============================================================================
# Through the real routes
# =============================================================================

def _seed():
    repo = get_repository()
    suffix = uuid.uuid4().hex[:8]
    org = f"org-{suffix}"
    assessment_id = f"ass-{suffix}"
    asyncio.run(repo.insert("assessments", {
        "id": assessment_id, "org_id": org, "title": "Screen",
        "status": "draft", "sections": [], "permissions": {},
    }))
    employer = PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin", org_id=org,
    )
    return assessment_id, employer


def _save(user, **kw):
    body = {
        "title": "My question", "type": QuestionType.CODING,
        "prompt": "Do a thing.", "difficulty": "medium", "tags": ["custom"],
    }
    body.update(kw)
    return asyncio.run(
        assessments.save_to_bank(assessments.SaveToBankRequest(**body), user)
    )


def test_a_new_org_sees_a_full_bank():
    _, employer = _seed()
    result = asyncio.run(assessments.list_bank(user=employer))
    check("a new org's bank is not empty", len(result["questions"]) >= 3,
          str(len(result["questions"])))
    check("and they are the built-ins",
          all(q["built_in"] for q in result["questions"]))
    check("the tag list comes with it", len(result["tags"]) > 0, str(result["tags"]))


def test_saving_adds_to_this_orgs_bank_only():
    _, mine = _seed()
    _, theirs = _seed()
    _save(mine, title="Private question", tags=["Secret", "secret"])

    ours = asyncio.run(assessments.list_bank(user=mine))["questions"]
    others = asyncio.run(assessments.list_bank(user=theirs))["questions"]
    check("the saved question is in my bank",
          any(q["title"] == "Private question" for q in ours), str(len(ours)))
    check("and not in theirs",
          not any(q["title"] == "Private question" for q in others), str(len(others)))

    saved = next(q for q in ours if q["title"] == "Private question")
    check("its tags were cleaned on the way in", saved["tags"] == ["secret"],
          str(saved["tags"]))
    check("and it is not marked built-in", saved["built_in"] is False)


def test_a_question_needs_a_title():
    _, employer = _seed()
    try:
        _save(employer, title="   ")
        check("a blank title is refused", False, "no error raised")
    except HTTPException as exc:
        check("a blank title is refused", exc.status_code == 400,
              f"{exc.status_code}: {exc.detail}")


def test_an_unrecognised_difficulty_is_stored_as_unset():
    _, employer = _seed()
    saved = _save(employer, title="Odd", difficulty="brutal")
    check("the label is dropped rather than stored",
          saved.difficulty is None, str(saved.difficulty))


def test_the_filters_reach_the_route():
    _, employer = _seed()
    _save(employer, title="Graph traversal", tags=["graphs", "python"], difficulty="hard")
    _save(employer, title="String reversal", tags=["strings"], difficulty="easy")

    by_tag = asyncio.run(assessments.list_bank(tags="graphs", user=employer))["questions"]
    check("the tag filter reaches the route",
          [q["title"] for q in by_tag] == ["Graph traversal"],
          str([q["title"] for q in by_tag]))

    by_text = asyncio.run(assessments.list_bank(q="reversal", user=employer))["questions"]
    check("the text search reaches the route",
          [q["title"] for q in by_text] == ["String reversal"],
          str([q["title"] for q in by_text]))

    by_difficulty = asyncio.run(
        assessments.list_bank(difficulty="hard", user=employer)
    )["questions"]
    check("the difficulty filter reaches the route",
          all(q["difficulty"] == "hard" for q in by_difficulty),
          str([q["difficulty"] for q in by_difficulty]))

    everything = asyncio.run(assessments.list_bank(user=employer))
    narrowed = asyncio.run(assessments.list_bank(tags="graphs", user=employer))
    # A tag list that shrinks as you filter cannot be used to widen a search
    # that has gone too narrow.
    check("the tag list does not shrink with the filter",
          narrowed["tags"] == everything["tags"], str(narrowed["tags"]))
    check("the total counts the whole bank, not the filtered slice",
          narrowed["total"] == everything["total"], str(narrowed["total"]))


def test_adding_a_builtin_to_an_assessment():
    assessment_id, employer = _seed()
    builtin = bank.BUILTINS[0]
    updated = asyncio.run(
        assessments.add_from_bank(
            assessment_id,
            assessments.AddFromBankRequest(question_id=builtin["id"]),
            employer,
        )
    )
    check("a section was created for it", len(updated.sections) == 1,
          str(len(updated.sections)))
    question = updated.sections[0].questions[0]
    check("the prompt came across", question.prompt == builtin["prompt"])
    # A fresh id, so the assessment's copy and the library entry are not the
    # same object in any sense a later edit could confuse.
    check("with a fresh id, not the bank's", question.id != builtin["id"],
          question.id)
    check("and the test cases came too",
          len(question.test_cases or []) == len(builtin["test_cases"]),
          str(question.test_cases))


def test_a_second_question_joins_the_same_section_when_asked():
    assessment_id, employer = _seed()
    first = asyncio.run(assessments.add_from_bank(
        assessment_id,
        assessments.AddFromBankRequest(question_id=bank.BUILTINS[0]["id"]),
        employer,
    ))
    section_id = first.sections[0].id
    second = asyncio.run(assessments.add_from_bank(
        assessment_id,
        assessments.AddFromBankRequest(
            question_id=bank.BUILTINS[1]["id"], section_id=section_id
        ),
        employer,
    ))
    check("no second section was created", len(second.sections) == 1,
          str(len(second.sections)))
    check("both questions are in it", len(second.sections[0].questions) == 2,
          str(len(second.sections[0].questions)))


def test_editing_the_bank_does_not_reach_an_assessment():
    assessment_id, employer = _seed()
    saved = _save(employer, title="Original", prompt="The original prompt.")
    asyncio.run(assessments.add_from_bank(
        assessment_id,
        assessments.AddFromBankRequest(question_id=saved.id),
        employer,
    ))

    repo = get_repository()
    asyncio.run(repo.update("question_bank", saved.id, {"prompt": "Rewritten."}))

    after = asyncio.run(assessments.get_assessment(assessment_id, employer))
    check("the assessment keeps the prompt it was built with",
          after.sections[0].questions[0].prompt == "The original prompt.",
          after.sections[0].questions[0].prompt)


def test_one_org_cannot_add_anothers_question():
    _, mine = _seed()
    their_assessment, theirs = _seed()
    saved = _save(mine, title="Mine")
    try:
        asyncio.run(assessments.add_from_bank(
            their_assessment,
            assessments.AddFromBankRequest(question_id=saved.id),
            theirs,
        ))
        check("a question from another org is refused", False, "no error raised")
    except HTTPException as exc:
        check("a question from another org is refused", exc.status_code == 404,
              f"{exc.status_code}: {exc.detail}")


def test_deleting_your_own_but_not_a_builtin():
    _, employer = _seed()
    saved = _save(employer, title="Disposable")
    asyncio.run(assessments.delete_from_bank(saved.id, employer))
    titles = [q["title"] for q in asyncio.run(assessments.list_bank(user=employer))["questions"]]
    check("your own question can be deleted", "Disposable" not in titles, str(titles))

    try:
        asyncio.run(assessments.delete_from_bank(bank.BUILTINS[0]["id"], employer))
        check("a built-in cannot be deleted", False, "no error raised")
    except HTTPException as exc:
        check("a built-in cannot be deleted", exc.status_code == 400,
              f"{exc.status_code}: {exc.detail}")


def test_one_org_cannot_delete_anothers():
    _, mine = _seed()
    _, theirs = _seed()
    saved = _save(mine, title="Mine")
    try:
        asyncio.run(assessments.delete_from_bank(saved.id, theirs))
        check("another org's question cannot be deleted", False, "no error raised")
    except HTTPException as exc:
        check("another org's question cannot be deleted", exc.status_code == 404,
              f"{exc.status_code}: {exc.detail}")


if __name__ == "__main__":
    print("=" * 62)
    print("QUESTION BANK -- a library, not a copy in every assessment")
    print("=" * 62)

    test_the_library_is_never_empty()
    test_a_builtin_is_recognisable_by_its_id()
    test_difficulty_is_what_the_author_said()
    test_tags_are_folded_and_deduplicated()

    test_tags_are_anded_not_ored()
    test_the_text_search_reaches_more_than_the_title()
    test_difficulty_and_type_filter()
    test_an_unlabelled_question_is_not_swept_into_a_difficulty()
    test_the_tag_list_counts_the_whole_bank()

    test_a_copy_leaves_the_banks_own_fields_behind()
    test_a_copy_does_not_share_its_lists()

    test_a_new_org_sees_a_full_bank()
    test_saving_adds_to_this_orgs_bank_only()
    test_a_question_needs_a_title()
    test_an_unrecognised_difficulty_is_stored_as_unset()
    test_the_filters_reach_the_route()
    test_adding_a_builtin_to_an_assessment()
    test_a_second_question_joins_the_same_section_when_asked()
    test_editing_the_bank_does_not_reach_an_assessment()
    test_one_org_cannot_add_anothers_question()
    test_deleting_your_own_but_not_a_builtin()
    test_one_org_cannot_delete_anothers()

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
