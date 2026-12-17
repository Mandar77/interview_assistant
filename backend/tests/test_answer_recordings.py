"""
A recorded answer reaches its reviewer and nobody else, and dies with its attempt.
Location: backend/tests/test_answer_recordings.py

Run: python tests/test_answer_recordings.py

What this is guarding
---------------------
These are recordings of named people answering interview questions, which
makes two failures serious in a way a wrong score is not:

* **The wrong person hears it.** A candidate must not reach another
  candidate's audio, and an employer must not reach an attempt outside their
  own organisation. Authorisation goes through `owned_attempt` -- the helper
  that once read `owner_id in (user.id, None)` and so matched every candidate
  against every unowned attempt. It is reused rather than rewritten for
  exactly that reason, and the cross-tenant cases below are the proof.

* **It outlives its deletion.** A recording is a row plus an object. Both
  paths that delete an attempt -- the retention sweep and "delete my account"
  -- used to remove rows only. Dropping the row without the object strands the
  audio in the bucket: unreachable, unexportable, and impossible to delete
  afterwards because nothing remembers the key. Several tests here assert on
  the STORE rather than on the row count, because the row count was never the
  thing at risk.

The uploads themselves lean on utils/uploads.py: size capped while reading,
format decided by magic bytes rather than the filename the client sent.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.INFO)

import asyncio  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import app as appmod  # noqa: E402
from config.settings import settings  # noqa: E402
from db import get_repository  # noqa: E402
from db.object_store import LocalObjectStore  # noqa: E402
from services.recording_service import routes as rec  # noqa: E402
from suite_guard import note_caller, report_unrun  # noqa: E402

client = TestClient(appmod.app)

PASSWORD = "correct-horse-battery-staple"
RUN = uuid.uuid4().hex[:8]
ATTEMPTS = "attempts"

#: A WebM/Matroska container starts with this EBML header. utils/uploads.py
#: sniffs it, which is the whole point: the filename is not evidence.
WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 64 + b"opus-ish payload"
NOT_AUDIO = b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n" + b"x" * 64

_passed = _failed = 0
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


_signups = 0


def signup(label, role="candidate", org=None):
    """Each account from its own apparent IP; signup is 5 per 15 minutes."""
    global _signups
    _signups += 1
    body = {
        "email": f"{label}-{RUN}@rec.example.com",
        "username": f"{label}{RUN}",
        "password": PASSWORD,
        "role": role,
    }
    if org:
        body["organization_name"] = org
    r = client.post("/api/v1/auth/signup", json=body,
                    headers={"X-Forwarded-For": f"198.51.100.{_signups}"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def me(tok):
    r = client.get("/api/v1/auth/me", headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()


def run(coro):
    return asyncio.run(coro)


def seed_attempt(*, candidate_id, org_id, status="started", submitted_at=None):
    """An attempt row, directly.

    Driving assessment -> assignment -> start over HTTP would test the
    assignment flow, which has its own suite. What matters here is what
    owned_attempt reads, and it reads this row.
    """
    attempt_id = f"att-{uuid.uuid4().hex[:10]}"
    row = {
        "id": attempt_id,
        "assessment_id": f"as-{RUN}",
        "assignment_id": f"ag-{RUN}",
        "candidate_user_id": candidate_id,
        "org_id": org_id,
        "status": status,
    }
    if submitted_at:
        row["submitted_at"] = submitted_at
    run(get_repository().insert(ATTEMPTS, row))
    return attempt_id


def upload(tok, attempt_id, question_id, payload=WEBM, filename="answer.webm"):
    return client.post(
        f"/api/v1/recordings/{attempt_id}/{question_id}",
        headers=auth(tok),
        files={"audio": (filename, payload, "audio/webm")},
    )


def playback(tok, attempt_id, question_id):
    return client.get(f"/api/v1/recordings/{attempt_id}/{question_id}", headers=auth(tok))


# A store rooted in a tempdir, so these tests never touch data/objects.
_TMP = tempfile.mkdtemp(prefix="rec-store-")
_ORIGINAL_DIR = settings.object_store_dir
settings.object_store_dir = _TMP


def stored_keys():
    """Every object key currently in the test store."""
    root = _TMP
    out = []
    for base, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(base, f), root).replace("\\", "/"))
    return sorted(out)


def rows_for(attempt_id):
    return run(get_repository().find(rec.COLLECTION, where={"attempt_id": attempt_id}))


# ===========================================================================
# The happy path
# ===========================================================================

def test_a_candidate_can_record_and_play_back_their_own_answer():
    tok = signup("owner")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")

    r = upload(tok, att, "q1")
    check("the upload succeeds", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    check("it returns a file_ref", bool(body.get("file_ref")), repr(body))
    check("the file_ref is scoped to the attempt",
          str(body.get("file_ref", "")).startswith(f"attempts/{att}/"), repr(body))
    check("it reports the byte count", body.get("bytes") == len(WEBM), repr(body))
    check("it does not leak the object key under another name",
          "object_key" not in body, repr(body))

    r = playback(tok, att, "q1")
    check("playback succeeds", r.status_code == 200, r.text[:200])
    check("local disk streams the audio rather than inventing a URL",
          r.headers.get("X-Recording-Mode") == "stream", dict(r.headers))
    check("the bytes come back unchanged", r.content == WEBM,
          f"{len(WEBM)} in, {len(r.content)} out")
    check("playback is not cached by anything in between",
          "no-store" in (r.headers.get("Cache-Control") or ""), dict(r.headers))


def test_recording_again_replaces_rather_than_duplicates():
    tok = signup("replace")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")

    upload(tok, att, "q1")
    second = WEBM + b"-take-two"
    upload(tok, att, "q1", payload=second)

    check("one answer is one row", len(rows_for(att)) == 1, str(len(rows_for(att))))
    r = playback(tok, att, "q1")
    check("the newer take is what plays", r.content == second,
          f"got {len(r.content)} bytes")


# ===========================================================================
# Who may reach it
# ===========================================================================

def test_another_candidate_cannot_reach_it():
    owner = signup("c-owner")
    other = signup("c-other")
    att = seed_attempt(candidate_id=me(owner)["id"], org_id=f"org-{RUN}")
    upload(owner, att, "q1")

    r = playback(other, att, "q1")
    check("another candidate cannot play it back", r.status_code == 403,
          f"got {r.status_code}")
    r = upload(other, att, "q1", payload=WEBM + b"-theirs")
    check("another candidate cannot record over it", r.status_code == 403,
          f"got {r.status_code}")
    check("and the original audio is untouched",
          playback(owner, att, "q1").content == WEBM, "it was overwritten")


def test_two_candidates_answering_the_same_question_do_not_collide():
    """The one the first draft of this suite could not see.

    Question ids come from the assessment, so every candidate attempting it
    has a question "q1". Key the recording row by question id alone and the
    second candidate's upload overwrites the first's row -- which now points
    at the second candidate's object. The first candidate then presses play
    and hears somebody else's interview.

    Every other test here creates one attempt and checks it immediately, so a
    collision between attempts was invisible to all of them.
    """
    a = signup("collide-a")
    b = signup("collide-b")
    att_a = seed_attempt(candidate_id=me(a)["id"], org_id=f"org-{RUN}")
    att_b = seed_attempt(candidate_id=me(b)["id"], org_id=f"org-{RUN}")

    audio_a = WEBM + b"-this-is-candidate-a"
    audio_b = WEBM + b"-this-is-candidate-b"
    check("A records", upload(a, att_a, "q1", payload=audio_a).status_code == 200)
    check("B records the same question id", upload(b, att_b, "q1", payload=audio_b).status_code == 200)

    check("each attempt kept its own row",
          len(rows_for(att_a)) == 1 and len(rows_for(att_b)) == 1,
          f"A has {len(rows_for(att_a))}, B has {len(rows_for(att_b))}")
    check("A hears A's answer, not B's",
          playback(a, att_a, "q1").content == audio_a,
          "A's playback returned the wrong audio")
    check("B hears B's answer",
          playback(b, att_b, "q1").content == audio_b,
          "B's playback returned the wrong audio")


def test_a_reviewer_in_the_same_organisation_can_listen():
    org = f"Org Rec {RUN}"
    emp = signup("emp-same", role="employer_admin", org=org)
    org_id = me(emp)["org_id"]
    cand = signup("c-same")
    att = seed_attempt(candidate_id=me(cand)["id"], org_id=org_id)
    upload(cand, att, "q1")

    r = playback(emp, att, "q1")
    check("the reviewer can play the answer back", r.status_code == 200,
          f"got {r.status_code}: {r.text[:120]}")
    check("and hears the same audio", r.content == WEBM, f"{len(r.content)} bytes")


def test_a_reviewer_in_another_organisation_cannot():
    org_a = f"Org RecA {RUN}"
    emp_a = signup("emp-a", role="employer_admin", org=org_a)
    emp_b = signup("emp-b", role="employer_admin", org=f"Org RecB {RUN}")
    cand = signup("c-tenant")
    att = seed_attempt(candidate_id=me(cand)["id"], org_id=me(emp_a)["org_id"])
    upload(cand, att, "q1")

    r = playback(emp_b, att, "q1")
    check("a reviewer from another org is refused", r.status_code == 403,
          f"got {r.status_code}")


def test_a_reviewer_cannot_record_an_answer():
    """Reading an attempt is expected. Adding audio to someone's answer is not."""
    org = f"Org RecW {RUN}"
    emp = signup("emp-write", role="employer_admin", org=org)
    cand = signup("c-write")
    att = seed_attempt(candidate_id=me(cand)["id"], org_id=me(emp)["org_id"])

    r = upload(emp, att, "q1")
    check("an employer cannot upload a recording", r.status_code == 403,
          f"got {r.status_code}")
    check("nothing was stored", rows_for(att) == [], repr(rows_for(att)))


def test_recording_requires_signing_in():
    att = seed_attempt(candidate_id="nobody", org_id=f"org-{RUN}")
    r = client.get(f"/api/v1/recordings/{att}/q1")
    check("playback without a token is refused", r.status_code in (401, 403),
          str(r.status_code))


def test_an_attempt_with_no_recorded_owner_belongs_to_nobody():
    """The bug ownership.py was written for: an unset owner must be a denial,
    never a wildcard that matches every candidate."""
    tok = signup("orphan")
    att = seed_attempt(candidate_id=None, org_id=f"org-{RUN}")

    r = upload(tok, att, "q1")
    check("an unowned attempt does not accept a stranger's recording",
          r.status_code == 403, f"got {r.status_code}")


# ===========================================================================
# What may be stored
# ===========================================================================

def test_a_file_that_is_not_audio_is_refused():
    """The filename says nothing. utils/uploads.py sniffs the content."""
    tok = signup("sniff")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")

    r = upload(tok, att, "q1", payload=NOT_AUDIO, filename="answer.webm")
    check("a non-audio payload named .webm is refused", r.status_code == 400,
          f"got {r.status_code}: {r.text[:120]}")
    check("nothing reached the store", rows_for(att) == [], repr(rows_for(att)))


def test_an_empty_upload_is_refused():
    tok = signup("empty")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")
    r = upload(tok, att, "q1", payload=b"")
    check("an empty file is refused", r.status_code == 400, f"got {r.status_code}")


def test_a_question_id_cannot_climb_out_of_the_attempt():
    tok = signup("traverse")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")
    before = stored_keys()

    for bad in ("../../escape", "a/b", "..", "a\\b"):
        r = client.post(
            f"/api/v1/recordings/{att}/{bad}",
            headers=auth(tok),
            files={"audio": ("a.webm", WEBM, "audio/webm")},
        )
        check(f"question_id {bad!r} is refused", r.status_code in (404, 422),
              f"got {r.status_code}")
    check("no object was written outside the attempt's prefix",
          stored_keys() == before, f"new keys: {set(stored_keys()) - set(before)}")


def test_recording_stops_once_the_attempt_is_submitted():
    """Otherwise the transcript a reviewer reads and the audio they hear can
    come from different sittings."""
    tok = signup("sealed")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")

    run(get_repository().update(ATTEMPTS, att,
                                {"status": "submitted",
                                 "submitted_at": "2026-12-13T00:00:00+00:00"}))

    r = upload(tok, att, "q1", payload=WEBM + b"-after-the-bell")
    check("a submitted attempt refuses a new recording", r.status_code == 409,
          f"got {r.status_code}")
    check("the refusal explains why", "submitted" in r.text.lower(), r.text[:160])
    check("the original recording is intact",
          playback(tok, att, "q1").content == WEBM, "it was replaced")


# ===========================================================================
# When things are missing
# ===========================================================================

def test_playback_of_an_answer_never_recorded():
    tok = signup("norec")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")
    r = playback(tok, att, "q-never")
    check("playback of a missing recording is a 404", r.status_code == 404,
          f"got {r.status_code}")


def test_a_row_whose_audio_vanished_says_so():
    """Not a 200 with an empty body: a reviewer has to be able to tell
    "nothing was said" from "the file is gone"."""
    tok = signup("vanished")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")

    # Delete the object behind its back, leaving the row.
    row = rows_for(att)[0]
    run(LocalObjectStore(_TMP).delete(row["object_key"]))

    r = playback(tok, att, "q1")
    check("a recording whose audio is gone is a 404", r.status_code == 404,
          f"got {r.status_code}")
    check("and the message says the audio is missing, not the answer",
          "missing from storage" in r.text, r.text[:160])


def test_a_store_that_can_sign_hands_back_a_url_instead_of_bytes():
    """The point of signed URLs: a 512 MB instance running an interview should
    not also be serving media."""
    tok = signup("signed")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")

    class SigningStore(LocalObjectStore):
        async def signed_url(self, key, *, expires_in=3600):
            return f"https://example-project.supabase.co/storage/v1/signed/{key}?e={expires_in}"

    original = rec.build_from_settings
    rec.build_from_settings = lambda: SigningStore(_TMP)
    try:
        r = playback(tok, att, "q1")
    finally:
        rec.build_from_settings = original

    check("playback returns a URL when the store can sign", r.status_code == 200,
          r.text[:160])
    body = r.json() if r.status_code == 200 else {}
    check("the mode says url", body.get("mode") == "url", repr(body))
    check("the URL is absolute", str(body.get("url", "")).startswith("https://"),
          repr(body))
    check("the lifetime is reported", body.get("expires_in") == rec.PLAYBACK_URL_SECONDS,
          repr(body))
    # 15 minutes, pinned. Asserting against the constant alone would pass
    # just as happily if it were raised to a year.
    check("the playback link lasts fifteen minutes",
          rec.PLAYBACK_URL_SECONDS == 900, str(rec.PLAYBACK_URL_SECONDS))


# ===========================================================================
# It has to die with the attempt
# ===========================================================================

def test_account_erasure_deletes_the_audio_not_just_the_row():
    tok = signup("erase-rec")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")

    key = rows_for(att)[0]["object_key"]
    check("the object exists before erasure", key in stored_keys(), key)

    r = client.delete("/api/v1/auth/me", headers=auth(tok))
    check("the account deletes", r.status_code == 200, r.text[:200])
    counts = (r.json() or {}).get("deleted", {}) if r.status_code == 200 else {}
    check("the response accounts for the recording",
          counts.get("recordings") == 1, repr(counts))
    check("the row is gone", rows_for(att) == [], repr(rows_for(att)))
    # The one that actually matters.
    check("the audio is gone from the store", key not in stored_keys(),
          f"{key} is still in the bucket")


def test_the_export_lists_recordings():
    tok = signup("export-rec")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")

    r = client.get("/api/v1/auth/me/export", headers=auth(tok))
    check("the export succeeds", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    check("recordings appear in the export", "recordings" in body.get("data", body),
          sorted((body.get("data") or body).keys())[:12])


def test_deleting_an_attempt_takes_its_recordings_with_it():
    """delete_for_attempt is what both deletion paths call. Asserting the
    store, because the row was never the thing at risk."""
    tok = signup("purge")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")
    upload(tok, att, "q2")

    keys = [row["object_key"] for row in rows_for(att)]
    check("two recordings exist", len(keys) == 2, str(len(keys)))

    removed = run(rec.delete_for_attempt(att))
    check("it reports both", removed == 2, str(removed))
    check("both rows are gone", rows_for(att) == [], repr(rows_for(att)))
    check("both objects are gone from the store",
          all(k not in stored_keys() for k in keys),
          f"left behind: {[k for k in keys if k in stored_keys()]}")


def test_purging_a_recording_twice_is_not_an_error():
    """Retention sweeps re-run; a second pass must not halt one."""
    tok = signup("twice")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload(tok, att, "q1")
    row_id = rows_for(att)[0]["id"]

    check("the first purge reports it found audio", run(rec.purge_object(row_id)) is True)
    run(get_repository().delete(rec.COLLECTION, row_id))
    check("purging a row that no longer exists is False, not a crash",
          run(rec.purge_object(row_id)) is False)


PDF = b"%PDF-1.7\n" + b"x" * 64
NOT_A_DOCUMENT = b"\x00\x01\x02 binary junk \xff\xfe"


def upload_file(tok, attempt_id, question_id, payload=PDF, filename="answer.pdf"):
    return client.post(
        f"/api/v1/recordings/{attempt_id}/{question_id}/file",
        headers=auth(tok),
        files={"upload": (filename, payload, "application/pdf")},
    )


def test_a_candidate_can_upload_a_file_answer_and_get_it_back():
    tok = signup("uploader")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")

    r = upload_file(tok, att, "q1")
    check("the upload succeeds", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    check("it is recorded as a file, not audio", body.get("kind") == "file", repr(body))
    check("the file_ref lives under the attempt",
          str(body.get("file_ref", "")).startswith(f"attempts/{att}/files/"), repr(body))
    check("the candidate's filename is kept for the reviewer",
          body.get("filename") == "answer.pdf", repr(body.get("filename")))

    r = playback(tok, att, "q1")
    check("the bytes come back unchanged", r.content == PDF, f"{len(r.content)} bytes")
    check("and it is offered as a download, not rendered",
          "attachment" in (r.headers.get("Content-Disposition") or ""),
          repr(r.headers.get("Content-Disposition")))


def test_a_file_that_is_not_an_accepted_type_is_refused():
    tok = signup("badfile")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")
    r = upload_file(tok, att, "q1", payload=NOT_A_DOCUMENT, filename="answer.pdf")
    check("binary junk named .pdf is refused", r.status_code == 400,
          f"got {r.status_code}: {r.text[:120]}")
    check("nothing was stored", rows_for(att) == [], repr(rows_for(att)))


def test_safe_filename_neutralises_a_header_forging_name():
    """The name reaches Content-Disposition, where a newline or a quote is a
    header-splitting primitive rather than an untidy download.

    Asserted against safe_filename directly, because it cannot be reached
    through this client: httpx percent-encodes a multipart filename, so a
    newline arrives as "%0A" and the guard is never what stopped it. The
    integration case below is still worth having -- it shows the header is
    well-formed -- but it proves the transport, not this function, and a
    mutation removing safe_filename left it green.
    """
    from utils.uploads import safe_filename

    for nasty, why in [
        ('evil"' + chr(10) + "X-Injected: yes", "newline and quote"),
        ("a" + chr(13) + "b", "carriage return"),
        ('say "hello"', "bare quotes"),
        ("../../etc/passwd", "path traversal"),
    ]:
        cleaned = safe_filename(nasty)
        check(f"safe_filename strips a {why}",
              chr(10) not in cleaned and chr(13) not in cleaned and '"' not in cleaned
              and "/" not in cleaned,
              repr(cleaned))


def test_the_download_header_is_well_formed():
    """Belt to the above. Shows the header a reviewer's browser actually
    receives, with the caveat that this client encodes the hostile parts."""
    tok = signup("hdr")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")

    nasty = 'evil"' + chr(10) + "X-Injected: yes"
    r = upload_file(tok, att, "q1", filename=nasty)
    check("the upload is accepted", r.status_code == 200, r.text[:160])

    r = playback(tok, att, "q1")
    disposition = r.headers.get("Content-Disposition") or ""
    check("no newline survives into the header", chr(10) not in disposition, repr(disposition))
    check("no stray quote survives either",
          disposition.count('"') == 2, repr(disposition))
    check("and no injected header appeared", r.headers.get("X-Injected") is None,
          repr(r.headers.get("X-Injected")))


def test_a_binary_with_a_text_header_is_not_mistaken_for_text():
    """Plain text has no magic bytes, so it is the fallback -- which means
    the whole file has to decode, not a prefix. A prefix check passes any
    binary that happens to start with ASCII, and that file is then served
    back to a reviewer as text/plain."""
    tok = signup("asciihdr")
    att = seed_attempt(candidate_id=me(tok)["id"], org_id=f"org-{RUN}")

    sneaky = b"REPORT v1" + bytes([0, 1, 2, 3]) + b"binary tail"
    r = upload_file(tok, att, "q1", payload=sneaky, filename="report.txt")
    check("a binary with an ASCII header is refused", r.status_code == 400,
          f"got {r.status_code}: {r.text[:120]}")
    check("and nothing was stored", rows_for(att) == [], repr(rows_for(att)))


def test_a_file_answer_dies_with_its_attempt_like_a_recording_does():
    """The reason both kinds share one collection: one deletion path."""
    tok = signup("filepurge")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload_file(tok, att, "q1")
    upload(tok, att, "q2")  # an audio answer alongside it

    keys = [row["object_key"] for row in rows_for(att)]
    check("both artifacts exist", len(keys) == 2, str(len(keys)))

    removed = run(rec.delete_for_attempt(att))
    check("both are removed by the one path", removed == 2, str(removed))
    check("and both objects are gone from the store",
          all(k not in stored_keys() for k in keys),
          f"left behind: {[k for k in keys if k in stored_keys()]}")


def test_an_employer_cannot_upload_a_file_for_a_candidate():
    org = f"Org File {RUN}"
    emp = signup("emp-file", role="employer_admin", org=org)
    cand = signup("c-file")
    att = seed_attempt(candidate_id=me(cand)["id"], org_id=me(emp)["org_id"])

    r = upload_file(emp, att, "q1")
    check("an employer cannot upload an answer", r.status_code == 403,
          f"got {r.status_code}")


def test_a_reviewer_can_download_a_candidates_file():
    org = f"Org FileR {RUN}"
    emp = signup("emp-dl", role="employer_admin", org=org)
    cand = signup("c-dl")
    att = seed_attempt(candidate_id=me(cand)["id"], org_id=me(emp)["org_id"])
    upload_file(cand, att, "q1")

    r = playback(emp, att, "q1")
    check("the reviewer gets the file", r.status_code == 200, f"got {r.status_code}")
    check("with the same bytes", r.content == PDF, f"{len(r.content)} bytes")


def test_a_submitted_attempt_refuses_a_new_file():
    tok = signup("sealedfile")
    uid = me(tok)["id"]
    att = seed_attempt(candidate_id=uid, org_id=f"org-{RUN}")
    upload_file(tok, att, "q1")
    run(get_repository().update(ATTEMPTS, att,
                                {"status": "submitted",
                                 "submitted_at": "2026-12-16T00:00:00+00:00"}))

    r = upload_file(tok, att, "q1", payload=PDF + b"-after")
    check("a submitted attempt refuses a replacement file", r.status_code == 409,
          f"got {r.status_code}")
    check("the original is intact", playback(tok, att, "q1").content == PDF)


if __name__ == "__main__":
    print("=" * 62)
    print("ANSWER RECORDINGS -- reaches its reviewer, nobody else, and dies with the attempt")
    print("=" * 62)

    try:
        test_a_candidate_can_record_and_play_back_their_own_answer()
        test_recording_again_replaces_rather_than_duplicates()
        test_another_candidate_cannot_reach_it()
        test_two_candidates_answering_the_same_question_do_not_collide()
        test_a_reviewer_in_the_same_organisation_can_listen()
        test_a_reviewer_in_another_organisation_cannot()
        test_a_reviewer_cannot_record_an_answer()
        test_recording_requires_signing_in()
        test_an_attempt_with_no_recorded_owner_belongs_to_nobody()
        test_a_file_that_is_not_audio_is_refused()
        test_an_empty_upload_is_refused()
        test_a_question_id_cannot_climb_out_of_the_attempt()
        test_recording_stops_once_the_attempt_is_submitted()
        test_playback_of_an_answer_never_recorded()
        test_a_row_whose_audio_vanished_says_so()
        test_a_store_that_can_sign_hands_back_a_url_instead_of_bytes()
        test_account_erasure_deletes_the_audio_not_just_the_row()
        test_the_export_lists_recordings()
        test_deleting_an_attempt_takes_its_recordings_with_it()
        test_purging_a_recording_twice_is_not_an_error()

        test_a_candidate_can_upload_a_file_answer_and_get_it_back()
        test_a_file_that_is_not_an_accepted_type_is_refused()
        test_safe_filename_neutralises_a_header_forging_name()
        test_the_download_header_is_well_formed()
        test_a_binary_with_a_text_header_is_not_mistaken_for_text()
        test_a_file_answer_dies_with_its_attempt_like_a_recording_does()
        test_an_employer_cannot_upload_a_file_for_a_candidate()
        test_a_reviewer_can_download_a_candidates_file()
        test_a_submitted_attempt_refuses_a_new_file()

        report_unrun(globals(), _ran)
    finally:
        settings.object_store_dir = _ORIGINAL_DIR
        shutil.rmtree(_TMP, ignore_errors=True)

    print("\n" + "=" * 62)
    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
