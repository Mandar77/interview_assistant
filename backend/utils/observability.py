"""
Structured logging and request correlation.
Location: backend/utils/observability.py

What was here before: `logging.basicConfig` with a human-readable format, no
request ids, and no redaction. That is fine while you are reading a terminal
and hopeless once logs are a stream you have to search. A user reports a
failure at 14:03; with plain text you grep a timestamp and hope. With a
request id on every line you pull the whole request.

Three things, all free:

* **JSON lines.** Render, and every log backend worth pointing at it, parses
  JSON into fields. `message` stays human-readable so tailing still works.

* **A request id per request.** Generated unless the caller supplied one, put
  in a context variable so every log line inside that request carries it
  without threading an argument through the call stack, and echoed in the
  `X-Request-ID` response header so a user can quote it in a bug report.

* **Redaction.** Tokens, keys and passwords reach logs by accident -- an
  exception that stringifies a request body, a debug line someone left in. A
  leaked API key in a log is a leaked API key. The patterns below are
  deliberately broad; a false positive costs a few obscured characters, a
  false negative costs a credential.

Deliberately not here: OpenTelemetry. It is the right answer at the point
there is more than one service to correlate across. With one FastAPI process,
the collector and its config would be more moving parts than signal.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid
from typing import Any, Dict

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# Set per request by RequestContextMiddleware. A ContextVar rather than a
# thread-local because FastAPI serves requests on an event loop, where one
# thread handles many concurrent requests and a thread-local would leak one
# request's id into another's logs.
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

REQUEST_ID_HEADER = "X-Request-ID"

# Applied to every rendered message. Each pattern keeps the identifying prefix
# and replaces the secret, so a log line still says *which* credential was
# involved without disclosing it.
_REDACTIONS = (
    # Bearer tokens and JWTs anywhere in the text.
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.I), r"\1<redacted>"),
    (re.compile(r"\beyJ[A-Za-z0-9._\-]{10,}"), "<redacted-jwt>"),
    # Common provider key shapes.
    (re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9]{12,}"), "<redacted-key>"),
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{16,}"), "<redacted-key>"),
    (re.compile(r"\bgsk_[A-Za-z0-9]{12,}"), "<redacted-key>"),
    # key=value / "key": "value" for anything that names itself a secret.
    (
        re.compile(
            r"((?:api[_-]?key|secret|token|password|passwd|authorization)"
            r"[\"']?\s*[:=]\s*[\"']?)([^\s,;&\"'}]{4,})",
            re.I,
        ),
        r"\1<redacted>",
    ),
)


# Anything that can end a log line or move a cursor. A user-supplied string
# containing a newline can forge a complete, plausible log entry -- CodeQL
# calls this py/log-injection and flagged 42 call sites here.
#
# The JSON formatter already escapes these, so production was not forgeable.
# The readable format used in development is, and "it is only a problem in the
# format we read with our own eyes" is a strange line to draw: dev logs are
# where an incident gets reconstructed. Stripping once here covers both
# formats and every call site, rather than asking each logging call to
# remember.
_CONTROL = re.compile(r"[\r\n\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    # U+2028/U+2029 are line terminators in JavaScript, so a log viewed in a
    # JS-based tool can be split on them even though Python does not treat
    # them as newlines.
    text = text.replace("\u2028", " ").replace("\u2029", " ")
    return _CONTROL.sub(" ", text)


class JsonFormatter(logging.Formatter):
    """One JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "request_id": request_id_var.get(),
        }
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        # Anything passed as `extra=` that is not a standard LogRecord field.
        for key, value in record.__dict__.items():
            if key not in _STANDARD_FIELDS and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = repr(value)
        return json.dumps(payload, ensure_ascii=False)


class ReadableFormatter(logging.Formatter):
    """The human-readable format, redacted like the JSON one.

    Local logs used a plain logging.Formatter, so the newline-stripping and
    key-redaction that `redact` performs ran ONLY in production. A crafted
    identifier -- an attempt id containing a newline, say -- could therefore
    forge a log line in a developer's terminal, and a token echoed into a
    message was printed in full.

    Low severity on its own: it is a developer's own terminal. But "the
    sanitiser only runs in production" is exactly the asymmetry that makes a
    later mistake expensive, and it means the behaviour being reasoned about
    in triage is not the behaviour being exercised while developing.
    """

    def __init__(self) -> None:
        super().__init__("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


_STANDARD_FIELDS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()
) | {"message", "asctime", "taskName"}


# Why `extra=` cannot forge a log line here, whatever CodeQL says
# ---------------------------------------------------------------
# py/log-injection fires on any request-derived value reaching a logging call,
# and this repository carries a couple of dozen of them. For values passed as
# `extra=` -- as opposed to interpolated into the message -- the finding does
# not survive contact with either formatter above:
#
#   * JsonFormatter puts the whole record through json.dumps. A newline inside
#     a value is encoded as an escape sequence, so it stays inside its own
#     JSON string and cannot start a line.
#   * ReadableFormatter's format string is asctime/name/levelname/message. It
#     references no `extra` field at all, so those values are never rendered,
#     and what is rendered goes through redact().
#
# So an `extra=` value is either escaped or absent. That is a property of this
# module rather than of any individual call site, which is why it is written
# down here instead of being re-argued at each one.
#
# It does NOT extend to values interpolated into the message itself. Those
# reach the output, and redact() stripping newlines is what stands between
# them and a forged line.


def configure_logging(debug: bool, json_logs: bool = True) -> None:
    """Install the formatter on the root handler.

    `json_logs=False` keeps the readable format, which is what you want when
    running locally -- JSON lines are for a machine to search, not for a person
    watching a terminal.
    """
    root = logging.getLogger()
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    if json_logs:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(ReadableFormatter())
    root.addHandler(handler)
    root.setLevel(logging.DEBUG if debug else logging.INFO)

    # These are useful at DEBUG and unbearable in production: httpx logs the
    # full URL of every outbound request, which is how a key in a query string
    # ends up in a log. Redaction covers it, but not logging it is better.
    for noisy in ("httpx", "httpcore", "urllib3", "asyncio", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request id, log the outcome, and time it."""

    async def dispatch(self, request: Request, call_next):
        incoming = request.headers.get(REQUEST_ID_HEADER, "").strip()
        # Accept a caller-supplied id so a trace survives across services, but
        # bound it: this value reaches every log line, and an unbounded header
        # is an easy way to flood them.
        rid = incoming[:64] if incoming else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)

        logger = logging.getLogger("http")
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "unhandled error",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)
            raise

        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers[REQUEST_ID_HEADER] = rid

        # Health checks run every 30s forever; logging them at INFO buries
        # everything else. Errors still surface because of the level check.
        is_probe = request.url.path in ("/health", "/livez", "/readyz")
        level = logging.WARNING if response.status_code >= 500 else (
            logging.DEBUG if is_probe else logging.INFO
        )
        logger.log(
            level,
            "%s %s -> %s",
            request.method,
            request.url.path,
            response.status_code,
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        request_id_var.reset(token)
        return response
