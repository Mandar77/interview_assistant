"""
A suite's guard on itself: every test it defines has to actually run.
Location: backend/tests/suite_guard.py

Why
---
Every suite here ends with a hand-written list of calls:

    test_the_first_thing()
    test_the_second_thing()

That is readable, keeps related cases together, and controls the order -- all
good reasons to prefer it over collecting functions automatically. It has one
failure mode, and the failure is silent: write a test, forget to add the line,
and the file now looks like it covers something it does not. Nothing is red,
the count goes up by zero, and the gap is invisible for exactly as long as
nobody reads the bottom of the file.

That happened in `test_rate_limit.py` while it was being written -- a test for
the health-check exemption sat defined and never executed. It was caught by
noticing the pass count had not moved, which is not a method.

How
---
`check()` notes which test function called it, and the runner asks for the
difference between the tests a module defines and the tests that recorded
anything. A test that runs but makes no assertions is reported too, which is
the right answer: it is not testing anything either.

Where it does nothing, and why it is there anyway
-------------------------------------------------
Seven suites (test_authorization, test_password_hashing, test_path_traversal,
test_prompt_injection, test_sql_repository, test_ssrf, test_websocket_guard)
define no `test_*` functions at all -- every `check()` sits directly inside
`main()`. They cannot suffer the bug this guards against, because there is no
list of calls to leave an entry out of, so here it is a no-op.

It is wired into them regardless: it costs one line, and it starts protecting
the moment somebody lifts a block of those checks into a function, which is
the likely direction those files grow. A directory where the guard is present
in some files and absent in others invites the question of which, every time.

Deliberately not pytest. These suites run as plain scripts on purpose -- no
collection magic, no plugins, runnable one at a time with `python
tests/test_x.py` -- and swapping that out to get a feature this file provides
in forty lines would be a poor trade.
"""

from __future__ import annotations

import inspect
from typing import Any, Dict, List, Set


def note_caller(ran: Set[str]) -> None:
    """Record the `test_*` function that called `check`.

    Two frames up: this function, then `check`, then the test. A helper that
    calls `check` on a test's behalf therefore credits the helper -- which is
    why `is_unrun` reports on what recorded nothing rather than trying to
    reconstruct a call tree.
    """
    stack = inspect.stack()
    for frame in stack[1:4]:
        name = frame.function
        if name.startswith("test_"):
            ran.add(name)
            return


def unrun(namespace: Dict[str, Any], ran: Set[str]) -> List[str]:
    """Test functions this module defines that never recorded a check."""
    defined = {
        name
        for name, value in list(namespace.items())
        if name.startswith("test_") and callable(value)
    }
    return sorted(defined - ran)


def report_unrun(namespace: Dict[str, Any], ran: Set[str]) -> int:
    """Print a FAIL line per unrun test and count it into the suite's total.

    Printed in the suite's own `[FAIL]` format so it lands where a reader is
    already looking, and added to `_failed` so the suite exits non-zero -- a
    warning nobody reads would leave the hole open.

    The counter is updated here rather than by the caller because some suites
    run their tests inside a function, where `_failed += n` would quietly
    create a local and change nothing.
    """
    missed = unrun(namespace, ran)
    for name in missed:
        print(f"  [FAIL] {name} is defined but never runs -- add it to the runner")
    if missed:
        namespace["_failed"] = namespace.get("_failed", 0) + len(missed)
    return len(missed)
