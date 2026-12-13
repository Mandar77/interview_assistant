"""
Path traversal tests.
Location: backend/tests/test_path_traversal.py

Run: python tests/test_path_traversal.py

session_store built file paths as ``storage_dir / f"{session_id}.json"`` with
session_id arriving unvalidated from a WebSocket query parameter and two form
fields. Reachable through save_session (write) and get_session (read), so it
was an arbitrary file write and read on the service account.

The absolute-path case is the one worth keeping a test for. pathlib's ``/``
DISCARDS the left operand when the right is absolute:

    Path("data/sessions") / "/etc/passwd.json"  ->  /etc/passwd.json

so a guard that only strips ".." looks correct and is not. Both cases are
asserted below.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.safe_paths import UnsafeIdentifier, safe_path_in, validate_identifier  # noqa: E402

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
        print(f"  [FAIL] {name} {detail}")


def blocked(base, sid):
    try:
        safe_path_in(base, sid, ".json")
        return False
    except UnsafeIdentifier:
        return True


def main() -> int:
    base = Path("data/sessions")

    print("\n[PATH] escapes are refused")
    for sid, label in [
        ("../../../../tmp/evil", "relative traversal"),
        ("..", "bare dotdot"),
        ("/etc/passwd", "absolute path (pathlib discards the base)"),
        ("C:/Windows/System32/x", "windows absolute"),
        ("a/b", "forward slash"),
        ("a\b", "backslash"),
        ("a\x00b", "null byte"),
        ("a\nb", "newline"),
        ("." * 300, "over-long"),
        ("", "empty"),
    ]:
        check(f"blocks {label}", blocked(base, sid), repr(sid[:30]))

    print("\n[PATH] legitimate ids still work")
    for sid in [
        "normal-abc123",
        "7b5a37e4-70d1-44ef-99a2-b56f83f15346",
        "under_score",
        "a",
        "A" * 128,
    ]:
        try:
            p = safe_path_in(base, sid, ".json")
            inside = p.is_relative_to(base.resolve())
            check(f"allows {sid[:24]!r}", inside, str(p))
        except UnsafeIdentifier as exc:
            check(f"allows {sid[:24]!r}", False, str(exc))

    print("\n[PATH] the resolved path really is contained")
    p = safe_path_in(base, "abc123", ".json")
    check("resolved path sits under the base", p.is_relative_to(base.resolve()), str(p))
    check("the filename is exactly the id plus suffix", p.name == "abc123.json", p.name)

    # "data/sessions-evil" must not count as inside "data/sessions"; a string
    # prefix comparison would say it is.
    check(
        "a sibling directory with a shared prefix is not 'inside'",
        not Path("data/sessions-evil").resolve().is_relative_to(base.resolve()),
    )

    print("\n[PATH] validate_identifier is usable on its own")
    check("returns the value when valid", validate_identifier("ok-123") == "ok-123")
    try:
        validate_identifier("../x")
        check("raises on traversal", False)
    except UnsafeIdentifier:
        check("raises on traversal", True)

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
