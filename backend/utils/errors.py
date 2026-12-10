"""
Turning an exception into a safe client response.
Location: backend/utils/errors.py

26 route handlers did some version of:

    raise HTTPException(status_code=500, detail=f"... failed: {str(e)}")

which hands the caller whatever the raising library chose to put in the
string: a filesystem path, a connection URL, a driver version, a fragment of
SQL, an upstream API's error body. CodeQL calls it py/stack-trace-exposure.
It is rarely the whole story on its own, and it is reliably the first half of
someone else's.

The tension worth naming: those messages exist because a bare "Internal server
error" is genuinely unhelpful, and stripping them makes support harder. So
this does not strip the information -- it moves it. The full exception goes to
the log with the request id already attached by RequestContextMiddleware, and
the client gets that same id. A user can quote eight characters from an error
page and the maintainer can find the exact traceback.

That is strictly better than the status quo for support, not merely safer:
`str(e)` was often a type name with no context, while the log carries the
whole stack.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException

from utils.observability import request_id_var

logger = logging.getLogger(__name__)


def internal_error(exc: Exception, context: str, status_code: int = 500) -> HTTPException:
    """Log `exc` in full and return an HTTPException safe to send.

    Usage:

        except Exception as e:
            raise internal_error(e, "Question generation")

    `context` is what the user was trying to do, phrased for them. It must not
    contain anything derived from the exception.
    """
    # Call sites inherited their wording from messages that already ended in
    # "failed", so appending it again produced "Skill parsing failed failed."
    # Normalising here keeps every call site free to pass whichever phrasing
    # reads naturally at that point in the code.
    context = context.strip().rstrip(".")
    for suffix in (" failed", " error"):
        if context.lower().endswith(suffix):
            context = context[: -len(suffix)].rstrip()
            break
    context = context or "Request"

    request_id = request_id_var.get()
    # exc_info so the traceback lands in the log, where it belongs.
    logger.error(
        "%s failed: %s",
        context,
        type(exc).__name__,
        exc_info=exc,
        extra={"context": context},
    )
    return HTTPException(
        status_code=status_code,
        detail=(
            f"{context} failed. If this keeps happening, quote reference "
            f"{request_id} when reporting it."
        ),
    )
