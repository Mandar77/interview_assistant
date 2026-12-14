"""
A setting that nothing reads is a switch that does nothing.
Location: backend/tests/test_settings_reachability.py

Run: python tests/test_settings_reachability.py

The defect
----------
`Settings` had 57 fields. Eight were read by no tracked module, and three of
those were named `enable_*`:

    enable_code_execution: bool = True
    enable_body_language: bool = True
    enable_hallucination_check: bool = True

They read as kill switches. They were not. Setting ENABLE_BODY_LANGUAGE=false
in the deployment's environment changed nothing at all: /api/v1/config went on
reporting `"body_language": true` from a hardcoded literal, the page went on
passing `enableMediaPipe={true}` to CameraPreview, MediaPipe went on sampling
the candidate's camera, and the rubric went on scoring what it collected and
feeding that into the combined result.

Dead at four layers, and every layer looked right on its own.

The other five were quieter but the same shape: four AWS settings (region,
key, secret, bucket name) for an account that is closed, with no object
storage anywhere in the tree and boto3 not even a dependency; and a
`database_url` holding a localhost postgres DSN, while the actual SQL backend
talks to Supabase over PostgREST and has never opened a postgres connection.

Why a test rather than a cleanup
--------------------------------
Deleting the eight takes a minute and buys nothing durable -- the ninth
arrives the same way the first eight did, one plausible-looking field at a
time, and nothing goes red. A setting is only a setting if something reads it,
so that is the thing to assert.

The scan is deliberately crude: attribute access, the quoted field name, or
the env-var spelling, anywhere in non-test backend Python. Crude in the
forgiving direction -- it will not flag a field that is read in some way it
does not recognise, and that is the right bias for a guard whose false
positives would be paid in people disabling it. ALLOWED below is the escape
hatch, and it costs a written reason.

Readers in tests do not count. A setting that only test code reads is exactly
as dead in production as one nothing reads at all.
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.WARNING)

from config.settings import Settings, settings  # noqa: E402
from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  PASS  {name}")
    else:
        _failed += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


# ---------------------------------------------------------------------------
# Settings that nothing reads, on purpose. Each needs a reason, and the reason
# has to be about why no code reads it -- not "we might need it later", which
# is how the first eight got here.
# ---------------------------------------------------------------------------
ALLOWED = {
    # (none today -- the eight that were here have been deleted or wired)
}

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def declared_fields() -> list:
    """Every field name on Settings, from the model itself, not the source."""
    return sorted(Settings.model_fields)


def reader_sources() -> dict:
    """Tracked backend Python that is allowed to count as a reader.

    settings.py itself is excluded (a field declaring itself is not a reader),
    and so is tests/ (see the module docstring).
    """
    try:
        listed = subprocess.run(
            # --others --exclude-standard adds files that exist but are not
            # committed yet, minus anything gitignored. Without it a brand-new
            # module does not count as a reader, so wiring a setting in the
            # same commit that adds it reports the setting as dead -- which it
            # did, the first time this suite met db/object_store.py.
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"],
            cwd=os.path.dirname(BACKEND),
            capture_output=True, text=True, check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        listed = []
        for root, _dirs, files in os.walk(BACKEND):
            if "venv" in root or "__pycache__" in root:
                continue
            listed += [os.path.join(root, f) for f in files if f.endswith(".py")]

    out = {}
    for rel in listed:
        path = rel if os.path.isabs(rel) else os.path.join(os.path.dirname(BACKEND), rel)
        norm = path.replace("\\", "/")
        if "/venv/" in norm or "config/settings.py" in norm:
            continue
        if "/backend/tests/" in norm or norm.endswith("/tests"):
            continue
        if "/backend/" not in norm:
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                out[norm] = fh.read()
        except OSError:
            pass
    return out


def is_read(field: str, sources: dict) -> bool:
    """True if any source looks like it reads `field`."""
    patterns = (
        re.compile(r"\." + re.escape(field) + r"\b"),          # settings.foo
        re.compile(r"[\"']" + re.escape(field) + r"[\"']"),    # getattr/dict access
        re.compile(r"\b" + field.upper() + r"\b"),             # os.getenv("FOO")
    )
    return any(p.search(text) for text in sources.values() for p in patterns)


def unread(fields, sources) -> list:
    return [f for f in fields if f not in ALLOWED and not is_read(f, sources)]


# ===========================================================================
# The guard
# ===========================================================================

def test_every_setting_is_read_by_something():
    fields = declared_fields()
    sources = reader_sources()
    check("there are sources to scan at all",
          len(sources) > 20, f"only {len(sources)} modules found")
    dead = unread(fields, sources)
    check("every declared setting has a reader",
          not dead,
          "read by nothing: " + ", ".join(dead) if dead else "")


def test_the_scan_would_notice_a_dead_setting():
    """The guard above is worthless if it cannot fail. Prove it can."""
    sources = {"fake.py": "x = settings.a_setting_that_is_read\n"}
    check("a field nobody reads is reported",
          unread(["a_setting_that_nothing_reads"], sources) ==
          ["a_setting_that_nothing_reads"],
          "the scan missed a plainly dead field")


def test_the_scan_does_not_flag_a_setting_that_is_read():
    sources = {"fake.py": "x = settings.a_setting_that_is_read\n"}
    check("attribute access counts as a reader",
          unread(["a_setting_that_is_read"], sources) == [])
    check("the env-var spelling counts as a reader",
          unread(["from_the_env"], {"f.py": 'os.getenv("FROM_THE_ENV")'}) == [])
    check("a quoted field name counts as a reader",
          unread(["by_name"], {"f.py": 'getattr(settings, "by_name")'}) == [])


def test_the_allowlist_cannot_rot():
    """An ALLOWED entry for a field that no longer exists hides nothing and
    misleads the next reader."""
    fields = set(declared_fields())
    stale = sorted(set(ALLOWED) - fields)
    check("no allowlist entry names a setting that is gone",
          not stale, "stale: " + ", ".join(stale) if stale else "")


def test_the_deleted_settings_are_really_gone():
    """Named individually so a revert is loud rather than quiet."""
    for name in ("database_url", "aws_region", "aws_access_key_id",
                 "aws_secret_access_key", "s3_bucket_name",
                 "enable_code_execution"):
        check(f"{name} is not a setting",
              name not in Settings.model_fields,
              "it is back, and nothing reads it")


# ===========================================================================
# The two flags that were dead now actually do something
# ===========================================================================

def test_body_language_off_means_not_assessed():
    from services.evaluation_service.rubric_scorer import RubricScorer

    metrics = {
        "eye_contact_percentage": 70.0,
        "posture_score": 0.8,
        "gesture_frequency": 3.0,
    }
    scorer = RubricScorer()
    original = settings.enable_body_language
    try:
        settings.enable_body_language = True
        on = scorer._score_body_language(metrics)
        check("with the flag on, real metrics are scored",
              on.assessed and on.score is not None, f"got {on.score!r}")

        settings.enable_body_language = False
        off = scorer._score_body_language(metrics)
        check("with the flag off, the engine reports not assessed",
              off.assessed is False, f"assessed={off.assessed!r}")
        check("with the flag off, there is no score to average in",
              off.score is None, f"score={off.score!r}")
        check("the reason says it was switched off, not that no camera ran",
              "switched off" in (off.feedback or "").lower(),
              repr(off.feedback))
    finally:
        settings.enable_body_language = original


def test_config_reports_the_real_body_language_setting():
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    original = settings.enable_body_language
    try:
        settings.enable_body_language = False
        body = client.get("/api/v1/config").json()
        check("/config reports body_language false when it is off",
              body["features"]["body_language"] is False,
              repr(body["features"].get("body_language")))

        settings.enable_body_language = True
        body = client.get("/api/v1/config").json()
        check("/config reports body_language true when it is on",
              body["features"]["body_language"] is True,
              repr(body["features"].get("body_language")))
    finally:
        settings.enable_body_language = original


def test_a_hallucination_check_that_did_not_run_does_not_score_zero():
    """0.0 is the *best* hallucination score. A skipped check reporting it
    would read as "nothing wrong with this answer"."""
    from fastapi.testclient import TestClient
    import app as app_module

    client = TestClient(app_module.app)
    original = settings.enable_hallucination_check
    try:
        settings.enable_hallucination_check = False
        r = client.post("/api/v1/evaluation/check-hallucinations",
                        json={"response_text": "I rewrote Kubernetes over a weekend."})
        check("the endpoint still answers when the check is off",
              r.status_code == 200, f"HTTP {r.status_code}: {r.text[:200]}")
        if r.status_code == 200:
            body = r.json()
            check("it says the answer was not assessed",
                  body.get("assessed") is False, repr(body.get("assessed")))
            check("it reports no score rather than a perfect one",
                  body.get("hallucination_score") is None,
                  repr(body.get("hallucination_score")))
            check("the assessment text says why",
                  "switched off" in body.get("overall_assessment", "").lower(),
                  repr(body.get("overall_assessment")))
    finally:
        settings.enable_hallucination_check = original


if __name__ == "__main__":
    print("=" * 62)
    print("SETTINGS REACHABILITY -- does any of this config do anything")
    print("=" * 62)

    test_every_setting_is_read_by_something()
    test_the_scan_would_notice_a_dead_setting()
    test_the_scan_does_not_flag_a_setting_that_is_read()
    test_the_allowlist_cannot_rot()
    test_the_deleted_settings_are_really_gone()
    test_body_language_off_means_not_assessed()
    test_config_reports_the_real_body_language_setting()
    test_a_hallucination_check_that_did_not_run_does_not_score_zero()

    report_unrun(globals(), _ran)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
