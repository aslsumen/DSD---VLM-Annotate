"""Typed API schemas (request/response contracts).

These models are the single source of truth for the HTTP contract documented in
docs/API_CONTRACTS.md.  Timestamps are always *source-video-relative seconds*
with a half-open interval ``[start_seconds, end_seconds)``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import (
    ClipStatus,
    ExportFormat,
    ExportStatus,
    JobKind,
    JobStatus,
    SearchStatus,
    SearchVideoStatus,
    UserRole,
    Verdict,
    VideoStatus,
)

# --------------------------------------------------------------------------- #
# Projects and actions
# --------------------------------------------------------------------------- #


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)

    @model_validator(mode="after")
    def _strip(self) -> ProjectCreate:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        return self


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


class ActionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=3, max_length=5000)

    @model_validator(mode="after")
    def _strip(self) -> ActionCreate:
        self.name = self.name.strip()
        self.description = self.description.strip()
        if not self.name or not self.description:
            raise ValueError("name and description are required")
        return self


class ActionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=3, max_length=5000)


class ActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- #
# Videos
# --------------------------------------------------------------------------- #


class VideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    dataset_id: int | None
    original_filename: str
    content_type: str
    size_bytes: int
    checksum_sha256: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    fps: float | None
    frame_count: int | None
    status: VideoStatus
    error_message: str | None
    created_at: datetime


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #


class JobCreate(BaseModel):
    """Body for POST /videos/{id}/jobs."""

    action_id: int
    adapter: str | None = Field(default=None, max_length=100)
    params: dict[str, object] = Field(default_factory=dict)


class BatchJobCreate(BaseModel):
    """Body for POST /projects/{id}/actions/{id}/jobs (one job per video)."""

    video_ids: list[int] | None = None  # None = every ready video in the project
    adapter: str | None = Field(default=None, max_length=100)
    params: dict[str, object] = Field(default_factory=dict)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: JobKind
    status: JobStatus
    project_id: int | None
    video_id: int | None
    action_id: int | None
    export_id: int | None
    progress: float
    attempts: int
    max_attempts: int
    adapter_name: str | None
    adapter_version: str | None
    error_code: str | None
    error_message: str | None
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    #: Per-stage progress of candidate proposal jobs (see app/job_stages.py); null for other jobs/old rows.
    stages: dict[str, Any] | None = None
    #: Server clock at response time: clients compute stage elapsed from it, not from their own clock.
    server_now: datetime = Field(default_factory=lambda: datetime.now(UTC))
    available_at: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


# --------------------------------------------------------------------------- #
# Candidates and annotations
# --------------------------------------------------------------------------- #


class AnnotationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    verdict: Verdict
    corrected_start_seconds: float | None
    corrected_end_seconds: float | None
    note: str
    reviewer: str
    #: Owner of the decision; ``None`` for rows saved before accounts existed.
    reviewer_user_id: int | None = None
    created_at: datetime
    updated_at: datetime


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    search_id: int | None
    video_id: int
    action_id: int | None
    start_seconds: float
    end_seconds: float
    preview_start_seconds: float
    preview_end_seconds: float
    rank: int
    score: float
    model_notes: str
    clip_status: ClipStatus
    clip_error: str | None
    review_state: Literal["unreviewed", "reviewed"]
    #: Bumped on every save/clear; the same value the response returns as ETag.
    review_version: int = 0
    annotation: AnnotationOut | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_orm_review_state(cls, value: object) -> object:
        # `review_state` is a Python property on the ORM model.
        return value


class AnnotationUpsert(BaseModel):
    verdict: Verdict
    corrected_start_seconds: float | None = Field(default=None, ge=0)
    corrected_end_seconds: float | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=2000)
    reviewer: str = Field(default="anonymous", max_length=100)

    @model_validator(mode="after")
    def _boundaries_together(self) -> AnnotationUpsert:
        if (self.corrected_start_seconds is None) != (self.corrected_end_seconds is None):
            raise ValueError(
                "corrected_start_seconds and corrected_end_seconds must be set together"
            )
        if (
            self.corrected_start_seconds is not None
            and self.corrected_end_seconds is not None
            and self.corrected_end_seconds <= self.corrected_start_seconds
        ):
            raise ValueError("corrected_end_seconds must be greater than corrected_start_seconds")
        return self


# --------------------------------------------------------------------------- #
# Exports and statistics
# --------------------------------------------------------------------------- #


class ExportCreate(BaseModel):
    include_unreviewed: bool = False
    #: EXP-2: rejected candidates are exported as negatives only when asked for.
    include_rejected: bool = False
    format: ExportFormat = ExportFormat.zip

    @field_validator("format", mode="before")
    @classmethod
    def _normalise_format(cls, value: object) -> object:
        if isinstance(value, str):
            key = value.strip().lower()
            aliases = {
                "activitynet.json": "activitynet",
                "activitynet-json": "activitynet",
                "thumos.csv": "thumos",
                "thumos-csv": "thumos",
                "openlabel.json": "openlabel",
                "openlabel-json": "openlabel",
                "bundle": "zip",
            }
            return aliases.get(key, key)
        return value


class ExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    dataset_id: int | None
    format: ExportFormat
    status: ExportStatus
    include_unreviewed: bool
    include_rejected: bool
    item_count: int
    size_bytes: int | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    has_file: bool = False


class ExportCreated(BaseModel):
    export: ExportOut
    job: JobOut


class ProjectStats(BaseModel):
    videos_total: int
    videos_ready: int
    candidates_total: int
    reviewed_total: int
    true_positive_total: int
    false_positive_total: int
    unreviewed_total: int
    jobs_running: int
    jobs_failed: int
    exports_ready: int


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    version: str
    environment: str
    database: str
    adapter: str
    #: Whether the server emails invitations and password-reset links.
    email_delivery: bool = False


class EmailSmtpOut(BaseModel):
    """The SMTP settings the API was started with. The password is never returned."""

    host: str
    port: int
    security: Literal["starttls", "ssl", "none"]
    username: str | None
    timeout_seconds: float


class EmailQueueOut(BaseModel):
    pending: int = 0
    sending: int = 0
    failed: int = 0


class EmailIssueOut(BaseModel):
    """An email that failed at least once. Its body, which holds the link, is never returned."""

    id: int
    kind: str
    recipient: str
    status: Literal["pending", "sending", "failed"]
    attempts: int
    last_error: str
    updated_at: datetime
    #: When a pending email is tried again; null once it is sending or given up.
    next_attempt_at: datetime | None


class EmailServiceOut(BaseModel):
    enabled: bool
    backend: Literal["disabled", "smtp", "console", "custom"]
    #: The ``package.module:Class`` of a custom sender.
    custom_backend: str | None
    mail_from: str | None
    public_url: str | None
    smtp: EmailSmtpOut | None
    max_attempts: int
    templates_overridden: bool
    queue: EmailQueueOut
    #: The oldest due email; long-waiting ones suggest the worker is not running.
    oldest_due_at: datetime | None
    #: Oldest sending attempt past the recovery timeout, if any.
    stuck_since: datetime | None
    delivery_late: bool
    #: Latest failures first, at most 20.
    issues: list[EmailIssueOut]


class EmailTestRequest(BaseModel):
    to: str = Field(min_length=3, max_length=320)


class EmailTestOut(BaseModel):
    to: str
    #: How it was sent, e.g. ``smtp mail.example.com:587 (starttls)``.
    sender: str


class EmailFailedCleared(BaseModel):
    removed: int


class ErrorOut(BaseModel):
    code: str
    message: str
    details: dict[str, object] | None = None


# --------------------------------------------------------------------------- #
# Identity and access (Sprint 3)
# --------------------------------------------------------------------------- #


class BootstrapRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserOut


class UserUpdate(BaseModel):
    """Administrator change to an existing account (USR-7): role and/or activation."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _one_change(self) -> UserUpdate:
        if self.role is None and self.is_active is None:
            raise ValueError("provide role or is_active")
        return self


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: UserRole = UserRole.annotator


class InvitationCreated(BaseModel):
    id: int
    email: str
    role: UserRole
    expires_at: datetime
    # Returned once. Without email delivery the inviter shares the link; with it,
    # the link is also emailed and this copy is a fallback.
    token: str
    #: ``queued``: an invitation email is waiting for the worker; ``not_configured``:
    #: this server sends no email (``VLM_EMAIL_BACKEND=disabled``).
    email_delivery: Literal["queued", "not_configured"] = "not_configured"


class InvitationAccept(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=200)


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _strip(self) -> DatasetCreate:
        """Reject a blank name, as ProjectCreate and ActionCreate already do.

        Without this, ``{"name": "   "}`` passed ``min_length`` and stored an
        empty dataset name.
        """
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        return self


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    deletion_etag: str

    id: int
    name: str
    description: str
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime


class DatasetStats(BaseModel):
    deletion_etag: str
    videos: int
    searches: int = 0
    total: int = 0
    reviewed: int = 0


class DatasetMemberAdd(BaseModel):
    user_id: int | None = None
    email: str | None = Field(default=None, max_length=320)


class DatasetMemberOut(BaseModel):
    user_id: int
    email: str
    full_name: str
    role: UserRole
    created_at: datetime


# --------------------------------------------------------------------------- #
# Prompt refinement (Gemini)
# --------------------------------------------------------------------------- #


class PromptRefineRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=5000)
    instructions: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _normalise_instructions(self) -> PromptRefineRequest:
        """No custom instruction means the client wants the built-in rewrite.

        The browser sends no field at all for the default one-click action;
        whitespace-only values from a collapsed textarea must behave the same
        way instead of overriding the default with an empty instruction.
        """
        if self.instructions is not None:
            cleaned = self.instructions.strip()
            self.instructions = cleaned or None
        return self


class PromptRefineOut(BaseModel):
    refined_prompt: str
    improvements: list[str] = []
    suggestions: list[str] = []
    model: str | None = None


# --------------------------------------------------------------------------- #
# Searches (Sprint 3)
# --------------------------------------------------------------------------- #


class SearchCreate(BaseModel):
    """Body for POST /datasets/{dataset_id}/searches."""

    prompt: str = Field(min_length=1, max_length=5000)
    title: str | None = Field(default=None, max_length=200)
    video_ids: list[int] | None = Field(
        default=None, min_length=1
    )  # None = every ready video in the dataset
    adapter_name: str | None = Field(default=None, max_length=100)
    params: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _strip(self) -> SearchCreate:
        self.prompt = self.prompt.strip()
        if not self.prompt:
            raise ValueError("prompt must not be blank")
        if self.title is not None:
            self.title = self.title.strip() or None
        return self


class SearchVideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_id: int
    video_id: int
    job_id: int | None
    status: SearchVideoStatus
    error_message: str | None


class SearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    prompt: str
    title: str | None
    status: SearchStatus
    created_by_id: int | None
    created_at: datetime
    finished_at: datetime | None
    error_message: str | None
    total_videos: int = 0
    queued_videos: int = 0
    running_videos: int = 0
    done_videos: int = 0
    failed_videos: int = 0
    #: Subset of failed_videos whose job was canceled (kept for API compatibility:
    #: an all-canceled search still has status "failed" with "Job canceled").
    canceled_videos: int = 0
    candidates_total: int = 0
    reviewed_total: int = 0
    # Mean per-video progress (done/failed = 1, queued = 0, running = job progress).
    progress: float = 0.0
    #: Earliest claimed video job; lets clients show batch elapsed time.
    started_at: datetime | None = None
    #: Seconds from started_at to the last finish (terminal) or now (active / queued).
    elapsed_seconds: float = 0.0


class SearchDetailOut(SearchOut):
    videos: list[SearchVideoOut] = []
    #: Ready videos of the dataset this search has not run on yet (DS-7):
    #: ``POST /datasets/{id}/searches/{search_id}/extend`` queues them.
    new_videos: int = 0



class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=1)
    new_password: str = Field(min_length=1)


class PasswordResetLinkCreate(BaseModel):
    """Administrative single-use reset link target (exactly one selector)."""

    user_id: int | None = Field(default=None, ge=1)
    email: str | None = Field(default=None, min_length=3, max_length=320)

    @model_validator(mode="after")
    def _one_target(self) -> PasswordResetLinkCreate:
        if (self.user_id is None) == (self.email is None):
            raise ValueError("provide exactly one of user_id or email")
        return self


class PasswordResetLinkOut(BaseModel):
    id: int
    user_id: int
    email: str
    expires_at: datetime
    #: Shown once to the administrator, like an invitation token.
    token: str
