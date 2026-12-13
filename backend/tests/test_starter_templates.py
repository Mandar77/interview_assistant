"""
Built-in assessment templates.
Location: backend/tests/test_starter_templates.py

Run: python tests/test_starter_templates.py

Templates were org-scoped and user-created, and rendered nowhere in the UI.
So a new organisation saw an empty list, and the AI-assisted format -- the
thing this product does that others do not -- was reachable only by an
author who already knew to enable allow_ai_assistant, add a coding question
and understand what pairing it with the defence grader buys them. A
capability nobody can discover is a capability nobody has.

What these hold:

  * the starters exist for every org, without seeding anything;
  * the AI-assisted one does NOT block copy and paste. Pasting from the
    assistant is the point of the format; blocking it would contradict the
    thing being measured and raise integrity flags for behaviour the
    assessment invites. That one setting is the whole difference between a
    coherent template and an incoherent one;
  * a starter id can never be mistaken for a stored one, and creating from
    a starter does not read another org's rows.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import logging  # noqa: E402
import uuid  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import HTTPException  # noqa: E402

from models.platform_schemas import AssessmentTemplate, PublicUser  # noqa: E402
from services.assessment_service import routes as assessments  # noqa: E402
from services.assessment_service.starters import (  # noqa: E402
    STARTER_PREFIX,
    STARTERS,
    get_starter,
    is_starter,
    starters_for,
)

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


def _employer(org=None):
    suffix = uuid.uuid4().hex[:8]
    return PublicUser(
        id=f"e-{suffix}", username=f"recruiter-{suffix}",
        email=f"r{suffix}@example.com", role="employer_admin",
        org_id=org or f"org-{suffix}",
    )


def test_the_starters_are_well_formed():
    print("\nShape")
    check("there is more than one", len(STARTERS) >= 2, str(len(STARTERS)))
    for t in starters_for("org-1"):
        # Must validate against the same model a saved template uses, so a
        # client needs no special case to render them.
        try:
            model = AssessmentTemplate(**t)
            check(f"{t['id']}: validates as a template", True)
        except Exception as exc:  # noqa: BLE001
            check(f"{t['id']}: validates as a template", False, repr(exc))
            continue
        check(f"{t['id']}: is marked built in", model.built_in is True)
        check(f"{t['id']}: has a description", len(model.description or "") > 40)
        check(f"{t['id']}: has at least one question",
              sum(len(s.questions) for s in model.sections) >= 1)


def test_the_ai_template_does_not_fight_itself():
    print("\nThe AI-assisted starter")
    t = get_starter(f"{STARTER_PREFIX}ai-assisted-coding")
    check("it exists", t is not None)
    perms = (t or {}).get("permissions", {})

    check("the assistant is allowed", perms.get("allow_ai_assistant") is True)
    # The one that matters. Pasting from the assistant IS the format;
    # blocking it would contradict what is being measured and flag the
    # candidate for behaviour the assessment invites.
    check("copy and paste is NOT blocked", perms.get("block_copy_paste") is False,
          str(perms.get("block_copy_paste")))
    check("tab switching is NOT blocked", perms.get("block_tab_switch") is False,
          str(perms.get("block_tab_switch")))
    # The defence is spoken, so the microphone is the one thing it needs.
    check("the microphone is required", perms.get("require_mic") is True)

    # The promise in the description, checked against the configuration that
    # has to keep it.
    #
    # This template shipped for a day saying the candidate "is then asked to
    # explain the code out loud" while nothing in the employer assessment
    # flow asked them anything. The description was true of the practice
    # interview and false of the product it was describing, and no test
    # noticed because no test compared the two.
    description = (t or {}).get("description", "").lower()
    promises_defence = "explain the code" in description
    check("the description promises a defence", promises_defence, description[:120])
    check("and the permissions deliver one",
          perms.get("require_code_defence") is True,
          str(perms.get("require_code_defence")))

    questions = [q for s in (t or {}).get("sections", []) for q in s.get("questions", [])]
    check("it has a coding question", any(q["type"] == "coding" for q in questions),
          str([q["type"] for q in questions]))
    coding = next(q for q in questions if q["type"] == "coding")
    check("with starter code to work from", bool(coding.get("starter_code")))
    check("and hidden tests, not only visible ones",
          any(tc.get("is_hidden") for tc in coding.get("test_cases") or []))


def test_the_classic_template_is_its_opposite():
    print("\nThe classic starter")
    t = get_starter(f"{STARTER_PREFIX}classic-coding")
    perms = (t or {}).get("permissions", {})
    check("it exists", t is not None)
    check("no assistant", perms.get("allow_ai_assistant") is False)
    # Useful only if it is actually the contrasting configuration.
    check("copy and paste IS blocked", perms.get("block_copy_paste") is True)
    check("fullscreen is enforced", perms.get("force_fullscreen") is True)
    # Off here so the comparison between the two templates isolates one
    # variable: the assistant.
    check("no defence either", perms.get("require_code_defence") is False,
          str(perms.get("require_code_defence")))

    ai = get_starter(f"{STARTER_PREFIX}ai-assisted-coding")
    ai_q = [q["prompt"] for s in ai["sections"] for q in s["questions"]]
    cl_q = [q["prompt"] for s in t["sections"] for q in s["questions"]]
    # Same question, different rules, so the two are comparable.
    check("it asks the same question as the AI one", ai_q == cl_q)


def test_ids_cannot_be_confused_with_stored_ones():
    print("\nIdentity")
    for t in STARTERS:
        check(f"{t['id']} is namespaced", is_starter(t["id"]))
    check("a uuid is not a starter", not is_starter(str(uuid.uuid4())))
    check("empty is not a starter", not is_starter(""))
    check("None is not a starter", not is_starter(None))
    check("an unknown starter id resolves to nothing",
          get_starter(f"{STARTER_PREFIX}nope") is None)


def test_every_org_sees_them():
    print("\nAvailability")
    a, b = _employer(), _employer()
    for user in (a, b):
        listed = asyncio.run(assessments.list_templates(user))
        ids = [t.id for t in listed]
        check(f"{user.org_id[:12]}: sees both starters",
              all(s["id"] in ids for s in STARTERS), str(ids))
        check(f"{user.org_id[:12]}: they are stamped with this org",
              all(t.org_id == user.org_id for t in listed if t.built_in), str(ids))

    # No seeding, so an org created a year ago gets today's wording.
    check("starters are not stored rows",
          len(asyncio.run(assessments.list_templates(a))) >= len(STARTERS))


def test_creating_from_a_starter():
    print("\nCreating from one")
    user = _employer()
    created = asyncio.run(
        assessments.create_from_template(f"{STARTER_PREFIX}ai-assisted-coding", user)
    )
    check("an assessment comes back", bool(created.id))
    check("it belongs to this org", created.org_id == user.org_id)
    check("the assistant permission carries over",
          created.permissions.allow_ai_assistant is True)
    # The setting that makes the format coherent has to survive the copy.
    check("and so does NOT blocking paste",
          created.permissions.block_copy_paste is False,
          str(created.permissions.block_copy_paste))
    check("the question carries over",
          sum(len(s.questions) for s in created.sections) >= 1)
    check("it records which template it came from",
          created.template_id == f"{STARTER_PREFIX}ai-assisted-coding",
          str(created.template_id))

    # It is a copy: editing the assessment must not change the starter.
    again = get_starter(f"{STARTER_PREFIX}ai-assisted-coding")
    check("the starter itself is untouched",
          again["permissions"]["allow_ai_assistant"] is True)


def test_an_unknown_template_is_a_404():
    print("\nUnknown ids")
    user = _employer()
    for bad in (f"{STARTER_PREFIX}does-not-exist", str(uuid.uuid4())):
        missing = None
        try:
            asyncio.run(assessments.create_from_template(bad, user))
        except HTTPException as exc:
            missing = exc
        check(f"{bad[:28]} is a 404",
              missing is not None and missing.status_code == 404,
              str(getattr(missing, "status_code", None)))


def test_another_orgs_saved_template_is_not_reachable():
    print("\nOwnership")
    from db import get_repository

    owner, stranger = _employer(), _employer()
    tmpl = AssessmentTemplate(
        org_id=owner.org_id, name="Theirs", description="private", sections=[],
    )
    asyncio.run(get_repository().insert("assessment_templates", tmpl.model_dump()))

    denied = None
    try:
        asyncio.run(assessments.create_from_template(tmpl.id, stranger))
    except HTTPException as exc:
        denied = exc
    check("a stranger cannot build from it",
          denied is not None and denied.status_code == 404,
          str(getattr(denied, "status_code", None)))

    listed = [t.id for t in asyncio.run(assessments.list_templates(stranger))]
    check("and does not see it listed", tmpl.id not in listed, str(listed))
    check("the owner does", tmpl.id in [t.id for t in asyncio.run(
        assessments.list_templates(owner))])


def main():
    print("=" * 70)
    print("BUILT-IN ASSESSMENT TEMPLATES")
    print("=" * 70)
    test_the_starters_are_well_formed()
    test_the_ai_template_does_not_fight_itself()
    test_the_classic_template_is_its_opposite()
    test_ids_cannot_be_confused_with_stored_ones()
    test_every_org_sees_them()
    test_creating_from_a_starter()
    test_an_unknown_template_is_a_404()
    test_another_orgs_saved_template_is_not_reachable()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
