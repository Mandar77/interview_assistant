"""
Mailer - send candidate communications via SMTP, log-only when unconfigured.
Location: backend/services/comms_service/mailer.py

Uses plain SMTP (Gmail SMTP / SES sandbox, both free). If SMTP settings are
not provided, emails are logged and recorded as "logged" rather than sent, so
the recruiting workflow works end-to-end in dev without credentials.
"""

from __future__ import annotations

import logging

from utils.observability import request_id_var
import smtplib
from email.mime.text import MIMEText
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)


def send_email(to: str, subject: str, body: str) -> dict:
    """Send (or log) an email. Returns a delivery record."""
    sender = settings.smtp_from or settings.smtp_user or "no-reply@interview-assistant.local"

    if not settings.smtp_host or not settings.smtp_user:
        logger.info("[EMAIL:LOGGED] to=%s subject=%s\n%s", to, subject, body)
        return {"status": "logged", "to": to, "subject": subject}

    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = to

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password or "")
            server.sendmail(sender, [to], msg.as_string())
        logger.info("[EMAIL:SENT] to=%s subject=%s", to, subject)
        return {"status": "sent", "to": to, "subject": subject}
    except Exception as e:  # noqa: BLE001
        logger.error("Email send failed to %s: %s", to, e)
        # str(e) from an SMTP failure carries the server hostname, the
        # provider's own error body, sometimes a credentials path -- and this
        # dict is returned verbatim to the caller by three different routes
        # (comms decisions, ATS intake). CodeQL traced all three back here.
        #
        # The full exception is logged with the request id already attached by
        # RequestContextMiddleware; the caller gets the id and the fact that
        # sending failed, which is all they can act on anyway.
        return {
            "status": "error",
            "to": to,
            "subject": subject,
            "error": "Delivery failed.",
            "reference": request_id_var.get(),
        }


# --- Templated messages -----------------------------------------------------

def invite_email(candidate_name: str, assessment_title: str, link: str) -> tuple[str, str]:
    subject = f"You've been invited to an assessment: {assessment_title}"
    body = (
        f"Hi {candidate_name},\n\n"
        f"You've been invited to complete the assessment \"{assessment_title}\".\n\n"
        f"Start here: {link}\n\n"
        f"Good luck!\n"
    )
    return subject, body


def result_email(candidate_name: str, assessment_title: str, advanced: bool) -> tuple[str, str]:
    subject = f"Update on your assessment: {assessment_title}"
    if advanced:
        body = (
            f"Hi {candidate_name},\n\n"
            f"Great news — based on your \"{assessment_title}\" assessment, "
            f"we'd like to move you to the next round. We'll be in touch with next steps.\n\n"
            f"Best regards,\nThe Hiring Team\n"
        )
    else:
        body = (
            f"Hi {candidate_name},\n\n"
            f"Thank you for completing the \"{assessment_title}\" assessment and for your "
            f"interest. After careful review, we won't be moving forward at this time. "
            f"We genuinely appreciate your effort and wish you the best.\n\n"
            f"Best regards,\nThe Hiring Team\n"
        )
    return subject, body


def schedule_email(candidate_name: str, start_time: str, link: Optional[str]) -> tuple[str, str]:
    subject = "Your live interview is scheduled"
    body = (
        f"Hi {candidate_name},\n\n"
        f"Your live interview is scheduled for {start_time}.\n"
        + (f"Join link: {link}\n\n" if link else "\n")
        + "Looking forward to speaking with you!\n"
    )
    return subject, body


#: What happened to one candidate's invite. Stored on the assignment, so an
#: employer can see weeks later who was never actually reached.
INVITE_SENT = "sent"           # handed to an SMTP server
INVITE_LOGGED = "logged"       # no SMTP configured; written to the log instead
INVITE_NO_ACCOUNT = "no_account"   # assigned a username nobody has registered
INVITE_FAILED = "failed"       # SMTP was configured and refused it

#: Every value the field can hold, so a reader does not have to grep for them.
INVITE_STATUSES = (INVITE_SENT, INVITE_LOGGED, INVITE_NO_ACCOUNT, INVITE_FAILED)


def assessment_invite_link(base_url: str, assignment_id: Optional[str] = None) -> str:
    """Where the invite points. The assignment id lets the workspace open it."""
    base = (base_url or "").rstrip("/")
    return f"{base}/workspace?assignment={assignment_id}" if assignment_id else f"{base}/workspace"


def send_assessment_invite(
    *,
    candidate_email: Optional[str],
    candidate_name: str,
    assessment_title: str,
    base_url: str,
    assignment_id: Optional[str] = None,
) -> dict:
    """Invite one candidate to an assessment, and say what became of it.

    Shared by POST /assessments/{id}/assign and POST /recruiter/send-invite.
    Writing it twice is how the two would drift -- and the reason this exists
    at all is that assigning a candidate used to send nothing, while the route
    that did send had no caller.

    A candidate with no account cannot be emailed. That is reported as
    `no_account` rather than swallowed: "assigned" and "told" are different
    things, and the employer is the only one who can fix the difference.
    """
    link = assessment_invite_link(base_url, assignment_id)
    if not candidate_email:
        return {"status": INVITE_NO_ACCOUNT, "link": link}

    subject, body = invite_email(candidate_name, assessment_title, link)
    result = send_email(candidate_email, subject, body) or {}
    status = result.get("status")
    if status == "logged":
        return {"status": INVITE_LOGGED, "link": link}
    if status in ("sent", "ok", "delivered"):
        return {"status": INVITE_SENT, "link": link}
    return {"status": INVITE_FAILED, "link": link}
