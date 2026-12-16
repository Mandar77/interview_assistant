"""
Platform Schemas - data models for the two-sided hiring platform (Phase 9+).
Location: backend/models/platform_schemas.py

These cover accounts/tenancy (Phase 9), assessments (Phase 10), candidate
attempts + proctoring (Phase 11), culture grounding (Phase 12), and the
recruiting-workflow modules (Phase 13). They are kept separate from the
original ``schemas.py`` so the existing mock-interview flow is untouched.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, EmailStr, Field


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.utcnow().isoformat()


# =============================================================================
# Phase 9 - Accounts & Tenancy
# =============================================================================

class UserRole(str, Enum):
    CANDIDATE = "candidate"
    EMPLOYER_ADMIN = "employer_admin"
    EMPLOYER_MEMBER = "employer_member"


class Organization(BaseModel):
    id: str = Field(default_factory=_uuid)
    name: str
    slug: str
    website: Optional[str] = None
    created_by: Optional[str] = None
    created_at: str = Field(default_factory=_now)


class User(BaseModel):
    id: str = Field(default_factory=_uuid)
    email: EmailStr
    username: str
    full_name: Optional[str] = None
    role: UserRole = UserRole.CANDIDATE
    org_id: Optional[str] = None  # set for employer users
    password_hash: str = ""
    created_at: str = Field(default_factory=_now)


class SignupRequest(BaseModel):
    email: EmailStr
    username: str = Field(..., min_length=3, max_length=40)
    # NIST SP 800-63B-4 permits 8 only with a second factor enforced. There
    # is no MFA here, so the floor is 15. Full policy, including the breach
    # blocklist and bcrypt's 72-byte ceiling, lives in
    # services/auth_service/password_policy.py -- this is only the cheap check.
    password: str = Field(..., min_length=15, max_length=72)
    full_name: Optional[str] = None
    role: UserRole = UserRole.CANDIDATE
    organization_name: Optional[str] = None  # required for employer_admin signup


class JoinRequest(BaseModel):
    """Joining an organisation somebody invited you to.

    Separate from SignupRequest rather than a flag on it, for three reasons.

    There is no `role` and no `organization_name`: the invite decides both,
    so offering the fields would invite a choice the server discards -- and
    an invite to review must never be redeemable for an admin account.

    It is a different act. `/signup` creates an account AND an organisation;
    this joins one that exists.

    And it has a different abuse profile, which is the practical one. Open
    signup is driveable by anybody, so it is limited to five per fifteen
    minutes. This needs a 256-bit token an authenticated admin created, bound
    to one address, single use and expiring -- so it carries the loosest of
    the credential limits and onboarding a team stops taking an afternoon.
    """

    email: EmailStr
    username: str = Field(..., min_length=3, max_length=40)
    password: str = Field(..., min_length=15, max_length=72)
    full_name: Optional[str] = None
    invite_token: str


class OrgInviteRequest(BaseModel):
    """An admin asking for a link that lets one person join their org."""

    email: EmailStr
    #: employer_member or employer_admin. Anything else becomes
    #: employer_member -- the failure mode of a typo should be too little
    #: privilege, never too much.
    role: str = "employer_member"


class LoginRequest(BaseModel):
    email_or_username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: "PublicUser"


class PublicUser(BaseModel):
    """User shape safe to return to clients (no password hash)."""
    id: str
    email: EmailStr
    username: str
    full_name: Optional[str] = None
    role: UserRole
    org_id: Optional[str] = None


# =============================================================================
# Phase 10 - Assessments (Employer "Assessment Studio")
# =============================================================================

class QuestionType(str, Enum):
    """The question types an assessment can hold.

    Four of these are real end to end -- something authors them, AttemptRunner
    renders them, and the scorer scores them:

        mcq            the builder's "Add MCQ section"; auto-scored
        coding         the question bank and JD starters; auto-scored
        system_design  the question bank; AI-scored against a design rubric
        video_answer   the question bank; AI-scored, with a recorded answer

    The last two are **declared intent, not working features**. No authoring
    path produces either one: the builder only adds MCQ, the bank offers
    coding, system_design and video_answer, and the JD generator emits coding.
    So no assessment can contain one, and neither has a render branch or a
    scorer branch.

    Said plainly because the reverse assumption has already cost time here. A
    `video_answer` question fell through to a plain textarea for months
    because the type existed and looked supported, and a DiagramCanvas was
    nearly wired into assessments on the strength of the component existing.
    A name in an enum is not a feature.

    Implementing either means deciding the authoring story first -- and for
    file_upload, what scoring a file even means (manual review is the honest
    answer; `scoring_mode="manual"` already exists for it).
    """

    MCQ = "mcq"
    CODING = "coding"
    VIDEO_ANSWER = "video_answer"
    SYSTEM_DESIGN = "system_design"
    # Not authorable, not rendered, not scored. See the docstring.
    FILE_UPLOAD = "file_upload"
    LIVE_INTERVIEW = "live_interview"


class ScoringMode(str, Enum):
    AUTO = "auto"        # MCQ / coding — deterministic
    AI = "ai"            # spoken answers, body language, design
    MANUAL = "manual"    # recruiter scores by hand


class AssessmentStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class AssessmentPermissions(BaseModel):
    require_mic: bool = False
    require_camera: bool = False
    require_screen_share: bool = False
    force_fullscreen: bool = False
    block_tab_switch: bool = False
    block_copy_paste: bool = False
    watermark: bool = True
    # Offer the in-IDE assistant on coding questions.
    #
    # Off by default, so no existing assessment silently gains it. The
    # author is choosing what is being measured: with it on, the question
    # becomes "can you direct an assistant and account for the result",
    # which is a different and increasingly more relevant skill than
    # writing the solution unaided. Usage and code attribution are reported
    # to the reviewer either way.
    allow_ai_assistant: bool = False
    # Ask the candidate to defend the code they submitted, after they submit.
    #
    # Separate from allow_ai_assistant rather than implied by it. The two are
    # genuinely separable -- an unaided screen can still ask someone to
    # account for what they wrote -- and a behaviour hidden inside another
    # toggle is a behaviour the author cannot switch off when it does not
    # suit them. The builder turns both on together, because the pairing is
    # what the product is about, but it turns on a flag they can see.
    #
    # Off by default, so no existing assessment silently gains a stage.
    require_code_defence: bool = False


class MCQOption(BaseModel):
    id: str = Field(default_factory=_uuid)
    text: str
    is_correct: bool = False


class AssessmentQuestion(BaseModel):
    id: str = Field(default_factory=_uuid)
    type: QuestionType
    prompt: str
    # type-specific payloads (all optional)
    options: Optional[List[MCQOption]] = None          # mcq
    starter_code: Optional[Dict[str, str]] = None      # coding
    test_cases: Optional[List[dict]] = None            # coding
    expected_duration_mins: int = 5
    scoring_mode: ScoringMode = ScoringMode.AI
    max_score: float = 5.0
    skill_tags: List[str] = Field(default_factory=list)
    evaluation_criteria: List[str] = Field(default_factory=list)


class AssessmentSection(BaseModel):
    id: str = Field(default_factory=_uuid)
    title: str
    questions: List[AssessmentQuestion] = Field(default_factory=list)


class SetupGuide(BaseModel):
    kind: str = "text"  # text | youtube
    content: str = ""   # rich text or unlisted YouTube URL


class Assessment(BaseModel):
    id: str = Field(default_factory=_uuid)
    org_id: str
    title: str
    description: Optional[str] = None
    status: AssessmentStatus = AssessmentStatus.DRAFT
    sections: List[AssessmentSection] = Field(default_factory=list)
    permissions: AssessmentPermissions = Field(default_factory=AssessmentPermissions)
    setup_guides: List[SetupGuide] = Field(default_factory=list)
    job_description: Optional[str] = None
    template_id: Optional[str] = None
    # What a reviewer's scorecard asks about. None means the built-in set in
    # services/comms_service/scorecards.py, which is what every assessment
    # authored before scorecards existed uses. An author with their own
    # rubric names it here; an author without one is better served by four
    # generic axes than by an empty scorecard that makes each reviewer
    # invent their own and then compare incomparable numbers.
    scorecard_criteria: Optional[List[str]] = None
    # Hide the candidate's name from a reviewer until they have filed their
    # own review of that attempt. The same condition that releases other
    # people's reviews, deliberately: you form your judgement first, then
    # you see who it was and what everybody else thought.
    #
    # Off by default, so no existing assessment silently changes what its
    # reviewers see.
    blind_review: bool = False
    # How long a candidate gets, in minutes. None means "add up the questions",
    # which is what every assessment authored before this field existed does.
    # An author who wants a tighter or looser window sets it explicitly.
    duration_min: Optional[int] = None
    created_by: Optional[str] = None
    created_at: str = Field(default_factory=_now)

    def total_duration_min(self) -> int:
        """The window for this assessment, however it was configured.

        Falls back to the sum of the questions' own estimates so that an
        assessment written before `duration_min` existed still gets a real
        deadline rather than an unbounded one. The floor of one minute exists
        because an assessment with no questions must still produce a deadline
        in the future -- a zero-length window would expire the instant it was
        issued and lock the candidate out of their own attempt.
        """
        if self.duration_min is not None and self.duration_min > 0:
            return self.duration_min
        summed = sum(
            q.expected_duration_mins
            for section in self.sections
            for q in section.questions
        )
        return max(1, summed)


class AssessmentAssignment(BaseModel):
    id: str = Field(default_factory=_uuid)
    assessment_id: str
    org_id: str
    candidate_username: str
    candidate_user_id: Optional[str] = None
    status: str = "invited"  # invited | started | submitted | evaluated
    invited_at: str = Field(default_factory=_now)
    due_at: Optional[str] = None
    #: What became of the invite email: sent | logged | no_account | failed.
    #: Persisted rather than returned once, because "assigned" and "told" are
    #: different things and an employer needs to see weeks later which
    #: candidates were never actually reached. See comms_service/mailer.py.
    invite_status: str = "not_sent"


class AssessmentTemplate(BaseModel):
    """Phase 13E - reusable assessment flow (presets)."""
    id: str = Field(default_factory=_uuid)
    org_id: str
    name: str
    description: Optional[str] = None
    sections: List[AssessmentSection] = Field(default_factory=list)
    permissions: AssessmentPermissions = Field(default_factory=AssessmentPermissions)
    created_at: str = Field(default_factory=_now)
    # True for the built-in starters defined in
    # services/assessment_service/starters.py. They live in code rather than
    # in each org's rows, so they cannot be edited or deleted -- which is
    # the one thing a client needs to know about them.
    built_in: bool = False


class BankQuestion(BaseModel):
    """A question in the org's reusable library.

    A superset of AssessmentQuestion rather than a wrapper around one: the
    extra fields -- title, tags, difficulty -- are how an author FINDS a
    question, not part of what a candidate is asked, and they are dropped
    when one is copied into an assessment.
    """

    id: str = Field(default_factory=_uuid)
    org_id: str
    #: A short name for the list. The prompt is what a candidate reads; this
    #: is what an author scans twenty of.
    title: str
    #: What the author said, never inferred. None when nobody said anything:
    #: a label guessed from prompt length is a confident claim over no
    #: evidence, and a difficulty filter is only useful if the labels mean
    #: something.
    difficulty: Optional[str] = None
    tags: List[str] = Field(default_factory=list)

    type: QuestionType
    prompt: str
    options: Optional[List[MCQOption]] = None
    starter_code: Optional[Dict[str, str]] = None
    test_cases: Optional[List[dict]] = None
    expected_duration_mins: int = 20
    scoring_mode: ScoringMode = ScoringMode.MANUAL
    max_score: float = 10.0
    skill_tags: List[str] = Field(default_factory=list)
    evaluation_criteria: List[str] = Field(default_factory=list)

    created_by: Optional[str] = None
    created_at: str = Field(default_factory=_now)
    #: True for the built-ins defined in
    #: services/assessment_service/question_bank.py. They live in code rather
    #: than in each org's rows, so they cannot be edited or deleted -- which
    #: is the one thing a client needs to know about them.
    built_in: bool = False


# =============================================================================
# Phase 11 - Candidate Attempts & Proctoring
# =============================================================================

class ProctoringEventType(str, Enum):
    TAB_SWITCH = "tab_switch"
    FULLSCREEN_EXIT = "fullscreen_exit"
    FACE_LOST = "face_lost"
    MULTI_FACE = "multi_face_detected"
    MIC_MUTED = "mic_muted"
    PERMISSION_REVOKED = "permission_revoked"
    COPY_BLOCKED = "copy_blocked"
    PASTE_BLOCKED = "paste_blocked"


class ProctoringEvent(BaseModel):
    id: str = Field(default_factory=_uuid)
    attempt_id: str
    type: ProctoringEventType
    detail: Optional[str] = None
    at: str = Field(default_factory=_now)


class AnswerSubmission(BaseModel):
    question_id: str
    type: QuestionType
    # one of these is populated depending on type
    selected_option_ids: Optional[List[str]] = None
    code: Optional[str] = None
    language: Optional[str] = None
    transcript: Optional[str] = None
    file_ref: Optional[str] = None
    speech_metrics: Optional[dict] = None
    body_language_metrics: Optional[dict] = None


class AssessmentAttempt(BaseModel):
    id: str = Field(default_factory=_uuid)
    assignment_id: str
    assessment_id: str
    org_id: str
    candidate_user_id: Optional[str] = None
    candidate_username: str
    status: str = "started"  # started | submitted | evaluated
    answers: List[AnswerSubmission] = Field(default_factory=list)
    proctoring_summary: Dict[str, int] = Field(default_factory=dict)
    overall_score: Optional[float] = None
    started_at: str = Field(default_factory=_now)
    submitted_at: Optional[str] = None

    # ---- Timing -----------------------------------------------------------
    # The deadline is written once, when the attempt starts, and never
    # recomputed. A timer the client owns is not a timer: closing the tab,
    # reloading or editing a React state value would all reset it. Before this
    # existed an attempt had no deadline at all, so a "45-minute assessment"
    # could be taken over three days, and every page refresh minted a brand
    # new attempt with a brand new clock.
    deadline: Optional[str] = None
    # Per-candidate accommodation, e.g. 0.25 for 25% extra time. Stored on the
    # attempt rather than read live so that changing it mid-attempt cannot
    # move a deadline a candidate is already working against.
    extra_time_pct: float = 0.0
    # True when the window closed before the candidate pressed submit. The
    # work is still scored -- see autosaved_answers -- but a recruiter can see
    # that it was cut short rather than finished.
    expired: bool = False

    # ---- Autosave ---------------------------------------------------------
    # The last snapshot the candidate's browser sent. Two jobs: a refresh or a
    # crash resumes from here instead of losing everything, and when the
    # window closes this is what gets scored. Without it, enforcing a deadline
    # would mean destroying the work of anyone who ran out of time, which is
    # worse than having no deadline.
    autosaved_answers: List[AnswerSubmission] = Field(default_factory=list)
    autosaved_at: Optional[str] = None

    # ---- Defence ----------------------------------------------------------
    # The post-submit stage where the candidate explains the code they
    # submitted, graded against that code. Written once when the questions
    # are generated and once when they are graded; absent on every attempt
    # at an assessment that does not ask for one. Shape and reasoning:
    # services/proctoring_service/attempt_defence.py.
    defence: Optional[dict] = None


class StartAttemptRequest(BaseModel):
    assignment_id: str


class SubmitAttemptRequest(BaseModel):
    attempt_id: str
    answers: List[AnswerSubmission]


# =============================================================================
# Phase 13 - Recruiting Workflow
# =============================================================================

class RecruiterVerdict(str, Enum):
    ADVANCE = "advance"
    SCHEDULE_LIVE = "schedule_live"
    REJECT = "reject"
    PENDING = "pending"


class DecisionRequest(BaseModel):
    attempt_id: str
    verdict: RecruiterVerdict
    note: Optional[str] = None
    send_email: bool = False


class ReviewRequest(BaseModel):
    """One reviewer's structured opinion on one attempt.

    Separate from DecisionRequest because they are different acts. A decision
    is singular and goes to the candidate; a review is one person's reading
    and there may be several, which is exactly what the panel had no way to
    hold -- a second decision used to overwrite the first in place.
    """

    attempt_id: str
    #: `pending` is rejected by the route. A review with no opinion in it is
    #: not a review, and filing one would add a row to the count that says
    #: nothing to whoever reads the summary.
    verdict: RecruiterVerdict
    #: criterion name -> 1..4. Anything the assessment does not ask about, or
    #: outside the scale, is dropped rather than stored.
    ratings: Dict[str, int] = Field(default_factory=dict)
    note: Optional[str] = None


class Review(BaseModel):
    """A stored review. One per reviewer per attempt, upserted by that pair."""

    id: str
    attempt_id: str
    org_id: str
    reviewer_id: str
    reviewer_username: str
    verdict: str
    ratings: Dict[str, int] = Field(default_factory=dict)
    note: Optional[str] = None
    submitted_at: str = Field(default_factory=_now)


class ATSWebhookPayload(BaseModel):
    """Phase 13A - mock ATS candidate intake."""
    source: str = "greenhouse"  # greenhouse | workday | bamboohr
    candidate_email: EmailStr
    candidate_name: str
    candidate_username: Optional[str] = None
    job_title: Optional[str] = None
    assessment_id: str
    org_id: str


class InterviewSlot(BaseModel):
    """Phase 13F - live interview scheduler."""
    id: str = Field(default_factory=_uuid)
    org_id: str
    attempt_id: Optional[str] = None
    candidate_username: str
    interviewer: Optional[str] = None
    start_time: str
    end_time: str
    meeting_link: Optional[str] = None
    status: str = "scheduled"  # scheduled | completed | cancelled
    created_at: str = Field(default_factory=_now)


# Resolve forward reference (TokenResponse -> PublicUser)
TokenResponse.model_rebuild()
