"""
Recorded spoken answers: store one, play it back, and let nobody else near it.
Location: backend/services/recording_service/routes.py

The gap this fills
------------------
`video_answer` is a real question type. The question bank produces them
(`assessment_service/question_bank.py`), the scorer scores them
(`proctoring_service/scorer.py`), and `AnswerSubmission` has carried a
`file_ref` field for the resulting artifact since the schema was written.

Nothing ever populated `file_ref`, and AttemptRunner had no branch for the
type -- so a candidate asked to give a spoken answer fell through to a
textarea captioned "Type your answer...". The question type was reachable;
answering it as intended was not.

`SessionArtifact` in models/schemas.py was meant to be the record of a stored
file. It has an `s3_key` field, no callers at all, and the AWS account it
named is closed.

Audio, not video
----------------
The type is called `video_answer` and this stores audio. That is deliberate,
and the UI says so rather than pretending otherwise.

A ten-minute 720p WebM runs 50-100 MB. The upload path caps at 25 MB -- not an
arbitrary number, it is Groq's transcription limit, so a larger file could not
be transcribed anyway (`utils/uploads.py`). The instance has 512 MB of RAM,
and Supabase's free storage tier would be gone after a handful of attempts.
Opus audio is about 1 MB per five minutes, which fits all three budgets with
room to spare.

The transcript is the primary artifact either way. The recording is
corroboration: what a reviewer wants is to hear whether the person actually
said the thing the transcript claims, and audio answers that completely.

Decisions worth stating
-----------------------
**Authorisation is `owned_attempt`, reused rather than rewritten.** That
helper has a documented history of being subtly wrong -- it once read
`owner_id in (user.id, None)`, which let any candidate read any attempt whose
owner was unset. An auth check with that history is the last one to
copy-paste, so this calls it.

**Uploads stop at submission.** A recording that can be replaced after the
attempt is submitted is an integrity hole: the transcript a reviewer reads and
the audio they hear could come from different sittings.

**A row per recording, not a derived key.** Retention has to know what to
delete, and an object store cannot be listed cheaply. The row also carries the
content type and byte count, so playback does not have to guess.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile

from db import get_repository
from db.object_store import ObjectNotFound, build_from_settings
from models.platform_schemas import PublicUser
from services.auth_service.dependencies import get_current_user
from services.proctoring_service.ownership import owned_attempt
from utils.uploads import (
    DOCUMENT_CONTENT_TYPES,
    read_audio_upload,
    read_document_upload,
    safe_filename,
)

logger = logging.getLogger(__name__)

router = APIRouter()

#: Holds both kinds of attempt artifact: a recorded spoken answer and an
#: uploaded file. One collection on purpose -- retention and "delete my
#: account" both purge rows AND their objects through delete_for_attempt, and
#: a second collection would mean a second copy of that, which is the mistake
#: this codebase keeps having to undo. The name predates file uploads.
COLLECTION = "recordings"

KIND_AUDIO = "audio"
KIND_FILE = "file"

#: The same set the transcription endpoints accept. A recording a candidate
#: can upload but nothing can transcribe helps nobody.
ALLOWED_AUDIO_EXTENSIONS = frozenset({".wav", ".webm", ".ogg", ".mp3", ".m4a", ".flac"})

#: Browsers hand back WebM/Opus from MediaRecorder; the rest are for anyone
#: uploading a file by hand.
CONTENT_TYPES: Dict[str, str] = {
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
}

#: How long a playback link stays good. Long enough to listen to an answer and
#: come back to it, short enough that a leaked URL is not a standing door.
PLAYBACK_URL_SECONDS = 900

MAX_QUESTION_ID_CHARS = 128


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_id(attempt_id: str, question_id: str) -> str:
    return f"{attempt_id}:{question_id}"


def _object_key(attempt_id: str, question_id: str, extension: str) -> str:
    """Where the bytes live.

    Under `attempts/{attempt_id}/` so everything for one attempt shares a
    prefix -- which is what makes deleting an attempt's recordings a matter of
    knowing the attempt id rather than hunting the store.
    """
    return f"attempts/{attempt_id}/answers/{question_id}{extension}"


def _check_question_id(question_id: str) -> str:
    qid = (question_id or "").strip()
    if not qid or len(qid) > MAX_QUESTION_ID_CHARS:
        raise HTTPException(status_code=422, detail="question_id is missing or too long")
    # The id becomes part of an object key. safe_key in the store refuses
    # traversal, but refusing it here means the error says what is wrong
    # rather than surfacing as a storage failure.
    if "/" in qid or "\\" in qid or ".." in qid:
        raise HTTPException(
            status_code=422, detail="question_id may not contain path separators"
        )
    return qid


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    """What a caller may see. The object key stays server-side."""
    return {
        "attempt_id": row.get("attempt_id", ""),
        "question_id": row.get("question_id", ""),
        "kind": row.get("kind", KIND_AUDIO),
        "filename": row.get("filename"),
        "file_ref": row.get("file_ref", ""),
        "content_type": row.get("content_type", ""),
        "bytes": row.get("bytes", 0),
        "recorded_at": row.get("recorded_at", ""),
    }


@router.post("/{attempt_id}/{question_id}")
async def upload_answer_recording(
    attempt_id: str,
    question_id: str,
    audio: UploadFile = File(...),
    user: PublicUser = Depends(get_current_user),
):
    """Store the audio for one spoken answer.

    Only the candidate whose attempt this is, and only while it is still open.
    """
    qid = _check_question_id(question_id)
    attempt = await owned_attempt(attempt_id, user)

    if user.role != "candidate":
        # An employer reading an attempt is expected; an employer adding a
        # recording to someone's answer is not.
        raise HTTPException(
            status_code=403, detail="Only the candidate can record an answer"
        )

    if attempt.get("status") == "submitted" or attempt.get("submitted_at"):
        raise HTTPException(
            status_code=409,
            detail=(
                "This attempt has been submitted, so its recordings can no longer "
                "be changed."
            ),
        )

    # Size cap enforced while reading, and the format decided by magic bytes
    # rather than by the filename the client chose. See utils/uploads.py.
    data, extension = await read_audio_upload(audio, ALLOWED_AUDIO_EXTENSIONS)

    key = _object_key(attempt_id, qid, extension)
    content_type = CONTENT_TYPES.get(extension, "application/octet-stream")

    store = build_from_settings()
    await store.put(key, data, content_type=content_type)

    row = {
        "id": _row_id(attempt_id, qid),
        "attempt_id": attempt_id,
        "question_id": qid,
        "object_key": key,
        "file_ref": key,
        "content_type": content_type,
        "bytes": len(data),
        "kind": KIND_AUDIO,
        "recorded_at": _now(),
        # For the data-rights export, which looks up by the person.
        "candidate_user_id": attempt.get("candidate_user_id"),
        "org_id": attempt.get("org_id"),
    }
    repo = get_repository()
    await repo.upsert(COLLECTION, row)

    # Server-generated values only. safe_filename() strips the characters that
    # forge a log line, but the filename tells an operator nothing the ids do
    # not, so it is simply not logged -- the same choice PR #58 made.
    #
    # The id logged is the one on the row that was loaded and authorised rather
    # than the path parameter it was looked up by. They are equal by the time
    # this runs, since owned_attempt would have raised otherwise, but only one
    # of them is a value this process produced.
    #
    # CodeQL still reports py/log-injection here, because it tracks taint
    # through the repository lookup. See the note beside the formatters in
    # utils/observability.py for why an `extra=` value cannot forge a line in
    # this codebase under either of them.
    logger.info(
        "answer recording stored",
        extra={
            "attempt_id": attempt.get("id"),
            "bytes": len(data),
            "format": extension,
        },
    )
    return _public(row)


@router.post("/{attempt_id}/{question_id}/file")
async def upload_answer_file(
    attempt_id: str,
    question_id: str,
    upload: UploadFile = File(...),
    user: PublicUser = Depends(get_current_user),
):
    """Store the file a candidate uploaded for one answer.

    The same rules as a recording, for the same reasons: only the candidate
    whose attempt this is, only while it is open, size capped while reading,
    and the format decided by the bytes rather than by the name the client
    sent. It lands in the same collection so that deleting an attempt still
    takes exactly one code path.

    There is no auto-scoring. A file-upload question is `scoring_mode:
    "manual"`, which already reports "Pending manual review" -- inventing a
    number for a document nobody has opened would be worse than saying a
    human has not looked yet.
    """
    qid = _check_question_id(question_id)
    attempt = await owned_attempt(attempt_id, user)

    if user.role != "candidate":
        raise HTTPException(
            status_code=403, detail="Only the candidate can upload an answer"
        )
    if attempt.get("status") == "submitted" or attempt.get("submitted_at"):
        raise HTTPException(
            status_code=409,
            detail=(
                "This attempt has been submitted, so its files can no longer "
                "be changed."
            ),
        )

    data, extension = await read_document_upload(upload)
    key = f"attempts/{attempt_id}/files/{qid}{extension}"
    content_type = DOCUMENT_CONTENT_TYPES.get(extension, "application/octet-stream")

    store = build_from_settings()
    await store.put(key, data, content_type=content_type)

    row = {
        "id": _row_id(attempt_id, qid),
        "attempt_id": attempt_id,
        "question_id": qid,
        "kind": KIND_FILE,
        "object_key": key,
        "file_ref": key,
        "content_type": content_type,
        # Kept for the reviewer's download, sanitised because it is shown and
        # because it reaches a Content-Disposition header.
        "filename": safe_filename(upload.filename, fallback=f"answer{extension}"),
        "bytes": len(data),
        "recorded_at": _now(),
        "candidate_user_id": attempt.get("candidate_user_id"),
        "org_id": attempt.get("org_id"),
    }
    repo = get_repository()
    await repo.upsert(COLLECTION, row)

    logger.info(
        "answer file stored",
        extra={
            "attempt_id": attempt.get("id"),
            "bytes": len(data),
            "format": extension,
        },
    )
    return _public(row)


@router.get("/{attempt_id}/{question_id}")
async def play_answer_recording(
    attempt_id: str,
    question_id: str,
    user: PublicUser = Depends(get_current_user),
):
    """Play one recording back.

    The candidate who recorded it, or a reviewer in the organisation that owns
    the attempt. `owned_attempt` decides, because it is the check that has
    already been got wrong once and fixed.

    Returns a signed URL when the store can mint one, so the audio never
    passes through this process -- a 512 MB instance running an interview
    should not also be a media server. Local disk cannot sign, so there the
    bytes are streamed and the response says which happened.
    """
    qid = _check_question_id(question_id)
    await owned_attempt(attempt_id, user)

    repo = get_repository()
    row = await repo.get(COLLECTION, _row_id(attempt_id, qid))
    if not row:
        raise HTTPException(status_code=404, detail="No recording for that answer")

    store = build_from_settings()
    key = row.get("object_key") or ""

    url: Optional[str] = None
    try:
        url = await store.signed_url(key, expires_in=PLAYBACK_URL_SECONDS)
    except ObjectNotFound:
        raise HTTPException(
            status_code=404,
            detail="The recording is recorded but its audio is missing from storage.",
        ) from None

    if url:
        return {
            "mode": "url",
            "url": url,
            "expires_in": PLAYBACK_URL_SECONDS,
            "content_type": row.get("content_type", ""),
            "bytes": row.get("bytes", 0),
        }

    try:
        data = await store.get(key)
    except ObjectNotFound:
        raise HTTPException(
            status_code=404,
            detail="The recording is recorded but its audio is missing from storage.",
        ) from None

    # An uploaded file is offered as a download under the name the candidate
    # gave it; audio is played in place. The filename was sanitised on the
    # way in, which matters more here than there: it reaches a header, and a
    # newline or a quote in a Content-Disposition is a header-splitting
    # primitive rather than an untidy download.
    if row.get("kind") == KIND_FILE:
        name = row.get("filename") or "answer"
        disposition = f'attachment; filename="{name}"'
    else:
        disposition = "inline"

    return Response(
        content=data,
        media_type=row.get("content_type") or "application/octet-stream",
        headers={
            # Streamed rather than signed, and the caller can tell which.
            "X-Recording-Mode": "stream",
            "Content-Disposition": disposition,
            # Private: this is a recording of, or work by, a named person.
            "Cache-Control": "private, no-store",
        },
    )


# ===========================================================================
# Deleting a recording means deleting the audio, not just the row
# ===========================================================================
#
# Two places delete an attempt: the retention sweep and "delete my account".
# Both used to remove rows only, which for a recording is the wrong half. The
# row is a pointer; the audio is the thing. Drop the row and the file stays in
# the bucket -- unreachable, unexportable, impossible to delete afterwards
# because nothing remembers its key, and still a recording of a named person.
#
# So this lives here once and both callers use it, for the same reason
# ownership.py exists: the alternative to sharing it is writing it twice.


async def purge_object(row_id: str) -> bool:
    """Delete the stored audio behind one recordings row. True if there was any.

    Does not delete the row -- the caller does that, after this returns. The
    order matters: if the store is unreachable, the row survives, so the next
    sweep still knows which object to chase. A row deleted first would take
    the only pointer with it.
    """
    repo = get_repository()
    row = await repo.get(COLLECTION, row_id)
    if not row:
        return False
    key = row.get("object_key")
    if not key:
        return False
    # Already idempotent: the store treats a missing object as deleted.
    await build_from_settings().delete(key)
    return True


async def delete_for_attempt(attempt_id: str) -> int:
    """Every recording for one attempt, audio and rows. Returns how many."""
    repo = get_repository()
    rows = await repo.find(COLLECTION, where={"attempt_id": attempt_id})
    for row in rows:
        await purge_object(row["id"])
        await repo.delete(COLLECTION, row["id"])
    return len(rows)


async def recordings_for_user(user_id: str) -> list:
    """Rows belonging to one person, for the data-rights export."""
    if not user_id:
        return []
    return await get_repository().find(COLLECTION, where={"candidate_user_id": user_id})
