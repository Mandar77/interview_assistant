"""
Upload validation.
Location: backend/utils/uploads.py

The audio endpoints did `audio_bytes = await audio.read()` with no size limit,
which buffers the entire request body in memory. On a 512 MB free-tier
instance a single large upload is an out-of-memory kill -- no exploit needed,
just a big file and an endpoint that accepts it. That is the serious one.

The format check was also `os.path.splitext(audio.filename)`, trusting a
string the client chose. A filename says nothing about content: `payload.wav`
can hold anything, and the extension was then handed to the transcriber as the
format to decode.

So two checks, in this order, because the cheap one should reject first:

1. **Size, enforced while reading.** Checking after the read is pointless --
   the memory is already gone. `read_capped` reads in chunks and stops the
   moment the cap is passed. The Content-Length header is advisory and is not
   trusted; it is absent on chunked uploads and trivially wrong on any.

2. **Content sniffing.** Magic bytes decide the format, not the filename. The
   signatures below cover the container formats a browser's MediaRecorder
   actually produces plus the ones a person might upload by hand.

Not done here: decoding the file to prove it is playable. That means handing
untrusted bytes to ffmpeg, which is the component most likely to have a
parsing bug, and doing it *before* the size check would be worse than useless.
The transcriber already fails cleanly on a file it cannot decode.
"""

from __future__ import annotations

import logging
import re
from typing import Optional, Tuple

from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)

# 25 MB. Groq's transcription endpoint caps at 25 MB on the free tier, so a
# larger file cannot be transcribed anyway -- accepting it would mean buffering
# memory to produce an error. Roughly 25 minutes of Opus-encoded speech, far
# beyond a single interview answer.
MAX_AUDIO_BYTES = 25 * 1024 * 1024

CHUNK = 64 * 1024

# (offset, signature, extension). Checked in order; first match wins.
_SIGNATURES: Tuple[Tuple[int, bytes, str], ...] = (
    (0, b"RIFF", ".wav"),        # RIFF....WAVE
    (0, b"OggS", ".ogg"),
    (0, b"fLaC", ".flac"),
    (0, b"\x1aE\xdf\xa3", ".webm"),  # EBML: webm and matroska
    (0, b"ID3", ".mp3"),
    (4, b"ftyp", ".m4a"),        # ISO-BMFF: m4a, mp4, 3gp
)


class UploadRejected(HTTPException):
    """400 with a message meant for the caller."""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=400, detail=detail)


def sniff_audio_extension(head: bytes) -> Optional[str]:
    """Return the extension implied by the file's magic bytes, or None."""
    for offset, signature, ext in _SIGNATURES:
        if head[offset : offset + len(signature)] == signature:
            return ext
    # A bare MPEG audio frame has no ID3 tag: 0xFF followed by 0xE0-set bits.
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return ".mp3"
    return None


def safe_filename(name: Optional[str], fallback: str = "upload") -> str:
    """Strip anything that could escape a directory or confuse a log reader.

    The filename is never used to build a path here, but it is logged, and a
    name containing newlines can forge log entries in a line-oriented format.
    """
    if not name:
        return fallback
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^\w.\- ]", "_", name).strip(". ")
    return (name[:120] or fallback)


async def read_capped(upload: UploadFile, max_bytes: int = MAX_AUDIO_BYTES) -> bytes:
    """Read the upload, refusing it the moment it exceeds `max_bytes`.

    Checking the length after reading would mean the memory has already been
    allocated, which is the failure this is meant to prevent.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            logger.warning(
                "upload rejected: over size cap",
                extra={"limit_bytes": max_bytes, "upload_name": safe_filename(upload.filename)},
            )
            raise UploadRejected(
                f"Audio file is larger than {max_bytes // (1024 * 1024)} MB. "
                "Record a shorter answer, or split the file."
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def read_audio_upload(
    upload: UploadFile,
    allowed: frozenset[str],
    max_bytes: int = MAX_AUDIO_BYTES,
) -> Tuple[bytes, str]:
    """Validate and read an audio upload.

    Returns the bytes and the extension determined from CONTENT, not from the
    filename. Raises :class:`UploadRejected` with a usable message otherwise.
    """
    data = await read_capped(upload, max_bytes)

    if not data:
        raise UploadRejected("The uploaded file is empty.")

    sniffed = sniff_audio_extension(data[:64])
    if sniffed is None:
        raise UploadRejected(
            "That does not look like an audio file. Supported formats: "
            + ", ".join(sorted(e.lstrip('.') for e in allowed))
            + "."
        )

    if sniffed not in allowed:
        raise UploadRejected(
            f"Audio format '{sniffed.lstrip('.')}' is not supported here. "
            "Supported formats: " + ", ".join(sorted(e.lstrip('.') for e in allowed)) + "."
        )

    return data, sniffed


# ---------------------------------------------------------------------------
# Documents, for file-upload questions
# ---------------------------------------------------------------------------
#
# Same two checks in the same order as audio, for the same reasons: the size
# cap is enforced while reading because checking afterwards means the memory
# is already gone, and the format comes from the bytes because a filename is
# a string the client chose.

#: Smaller than the audio cap. A take-home answer is a document or an
#: archive of source, not a video, and a 512 MB instance holding several of
#: these in memory at once is the failure this bounds.
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024

#: (offset, signature, extension). First match wins.
_DOCUMENT_SIGNATURES: Tuple[Tuple[int, bytes, str], ...] = (
    (0, b"%PDF-", ".pdf"),
    # docx/xlsx/pptx are zip containers, and so is a zipped repository. They
    # are indistinguishable at the first four bytes, so this reports .zip and
    # the stored content type says the rest.
    (0, b"PK\x03\x04", ".zip"),
    (0, b"\x89PNG\r\n\x1a\n", ".png"),
    (0, b"\xff\xd8\xff", ".jpg"),
)

DOCUMENT_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".zip": "application/zip",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
}


def sniff_document_extension(head: bytes, whole: bytes) -> Optional[str]:
    """The extension implied by the content, or None if it is not a document.

    Plain text has no magic bytes, so it is the fallback rather than a
    signature: if the whole file decodes as UTF-8 and holds no control
    characters beyond ordinary whitespace, it is text. Checking the whole
    file and not a prefix matters -- a binary with an ASCII header would
    otherwise pass as text and be served back with a text content type.
    """
    for offset, signature, ext in _DOCUMENT_SIGNATURES:
        if head[offset : offset + len(signature)] == signature:
            return ext

    try:
        text = whole.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in text):
        return None
    return ".txt"


async def read_document_upload(
    upload: UploadFile, max_bytes: int = MAX_DOCUMENT_BYTES
) -> Tuple[bytes, str]:
    """Validate and read a document upload.

    Returns the bytes and the extension determined from CONTENT. Raises
    :class:`UploadRejected` with a message meant for the candidate otherwise.
    """
    data = await read_capped(upload, max_bytes)

    if not data:
        raise UploadRejected("The uploaded file is empty.")

    extension = sniff_document_extension(data[:16], data)
    if extension is None:
        raise UploadRejected(
            "That file type is not accepted. Upload a PDF, a zip, a PNG or "
            "JPEG image, or a plain-text file."
        )
    return data, extension
