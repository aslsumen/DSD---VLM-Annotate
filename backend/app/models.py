"""SQLAlchemy domain model for VLM Annotate.

Key invariants (see docs/DATABASE_SCHEMA.md):

* All media times are float seconds relative to the *source video*, half-open
  ``[start, end)``.
* A candidate stores three distinct boundaries: the model proposal, the padded
  preview window (used for clip extraction), and — on the annotation — the human
  correction.  They are never overwritten by each other.
* "Unreviewed" is the absence of an :class:`Annotation` row.  A binary verdict
  can only be ``true_positive`` or ``false_positive``, so an unreviewed
  candidate can never be silently exported as a negative.
"""

from __future__ import annotations

import enum
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from . import job_stages

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC datetimes on top of SQLite's naive storage."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def _history_processor(process: Any) -> Any:
    """Preserve unreadable history as raw data so the next assignment repairs it.

    Returning None for a damaged value would make SQLAlchemy skip the write
    when a successful login clears the history to NULL.
    """
    if process is None:
        return None

    def lenient(value: Any) -> Any:
        try:
            return process(value)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return value

    return lenient


class LoginFailureTime(UTCDateTime):
    """Tolerate SQLite conversion errors only for the first failed login."""

    cache_ok = True

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        return _history_processor(super().result_processor(dialect, coltype))


class LenientJSON(TypeDecorator):
    """The login history reader validates the contents after loading."""

    impl = JSON(none_as_null=True)
    cache_ok = True

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        return _history_processor(super().result_processor(dialect, coltype))


def utcnow() -> datetime:
    return datetime.now(UTC)


def _enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #


class VideoStatus(enum.StrEnum):
    uploaded = "uploaded"
    ready = "ready"
    failed = "failed"


class JobStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    canceled = "canceled"
    # Accepted British spelling alias (e.g. callers/tests checking `cancelled`);
    # the canonical stored/API value stays "canceled" for backward compatibility.
    cancelled = "canceled"


class JobKind(enum.StrEnum):
    candidate_proposal = "candidate_proposal"
    dataset_export = "dataset_export"


class ClipStatus(enum.StrEnum):
    pending = "pending"
    ready = "ready"
    failed = "failed"
    skipped = "skipped"


class Verdict(enum.StrEnum):
    true_positive = "true_positive"
    false_positive = "false_positive"


class ExportFormat(enum.StrEnum):
    zip = "zip"
    openlabel = "openlabel"
    activitynet = "activitynet"
    thumos = "thumos"


class ExportStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    ready = "ready"
    failed = "failed"


class UserRole(enum.StrEnum):
    """Global roles (customer decision, 2026-11-09): never per-dataset."""

    administrator = "administrator"
    dataset_admin = "dataset_admin"
    annotator = "annotator"


class SearchStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    partial = "partial"
    failed = "failed"


class SearchVideoStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


# --------------------------------------------------------------------------- #
# Entities
# --------------------------------------------------------------------------- #


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    actions: Mapped[list[ActionDefinition]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    videos: Mapped[list[Video]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )


class ActionDefinition(Base):
    """A natural-language description of the temporal action to look for."""

    __tablename__ = "action_definitions"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_action_project_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="actions")


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Set only for frame-accurate videos (constant frame rate, zero start, MP4/MOV);
    # `fps` is then the exact rate and the review UI works in frame numbers.
    frame_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[VideoStatus] = mapped_column(
        _enum(VideoStatus, "video_status"), nullable=False, default=VideoStatus.uploaded
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    project: Mapped[Project] = relationship(back_populates="videos")
    # ``passive_deletes`` so the database CASCADE in ``processing_jobs.video_id``
    # does the deleting.  Without it SQLAlchemy loads the children and NULLs the
    # foreign key instead, leaving an ownerless job that a running worker then
    # fails to persist candidates for (``PendingRollbackError``) and that no
    # dataset mapping can resolve.
    jobs: Mapped[list[ProcessingJob]] = relationship(
        back_populates="video", passive_deletes=True
    )

    __table_args__ = (CheckConstraint("size_bytes >= 0", name="ck_video_size_non_negative"),)


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_job_idempotency_key"),
        Index("ix_jobs_claim", "status", "available_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[JobKind] = mapped_column(_enum(JobKind, "job_kind"), nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        _enum(JobStatus, "job_status"), nullable=False, default=JobStatus.queued
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    video_id: Mapped[int | None] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=True, index=True
    )
    action_id: Mapped[int | None] = mapped_column(
        ForeignKey("action_definitions.id", ondelete="SET NULL"), nullable=True
    )
    export_id: Mapped[int | None] = mapped_column(
        ForeignKey("dataset_exports.id", ondelete="CASCADE"), nullable=True, unique=True
    )

    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    adapter_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    adapter_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # Attempt-scoped execution trace owned by the job's latest attempt: cleared
    # on retry/requeue and when a new attempt starts, and written under the
    # ownership fence on completion or adapter failure.
    diagnostics_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )

    # Per-stage progress of candidate proposal jobs (see app/job_stages.py); NULL for other kinds and old rows.
    stages_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    video: Mapped[Video | None] = relationship(back_populates="jobs")
    action: Mapped[ActionDefinition | None] = relationship()
    export: Mapped[DatasetExport | None] = relationship(back_populates="job")
    candidates: Mapped[list[Candidate]] = relationship(
        back_populates="job", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def diagnostics(self) -> dict[str, Any]:
        try:
            value = json.loads(self.diagnostics_json or "{}")
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    @property
    def stages(self) -> dict[str, Any] | None:
        """Stage detail for the API: live part only while running and for the current attempt."""
        return job_stages.public_view(
            self.stages_json, status=JobStatus(self.status).value, attempts=self.attempts
        )


class Candidate(Base):
    __tablename__ = "candidates"
    __table_args__ = (
        UniqueConstraint("job_id", "rank", name="uq_candidate_job_rank"),
        CheckConstraint("start_seconds >= 0", name="ck_candidate_start_non_negative"),
        CheckConstraint("end_seconds > start_seconds", name="ck_candidate_end_after_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    search_id: Mapped[int | None] = mapped_column(
        ForeignKey("searches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_id: Mapped[int] = mapped_column(
        ForeignKey("action_definitions.id", ondelete="SET NULL"), nullable=True
    )

    # Snapshot at prediction time. The owner can change on retry, and even a
    # restart of the same job can run a different adapter version.
    proposal_job_id: Mapped[int | None] = mapped_column(Integer)
    proposal_adapter_name: Mapped[str | None] = mapped_column(String(100))
    proposal_adapter_version: Mapped[str | None] = mapped_column(String(50))

    # Model proposal, source-video-relative seconds.
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    # Padded window actually cut for preview playback.
    preview_start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    preview_end_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    model_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    clip_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    clip_status: Mapped[ClipStatus] = mapped_column(
        _enum(ClipStatus, "clip_status"), nullable=False, default=ClipStatus.pending
    )
    clip_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Monotonic validator for this candidate's review history.  Bumped by every
    #: save and clear and returned as the ``ETag``; an integer survives a clock
    #: that repeats and distinguishes the lifetimes of a re-created decision,
    #: which a timestamp cannot (docs/REVIEW_API_CONTRACT.md §5.1).
    review_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    job: Mapped[ProcessingJob] = relationship(back_populates="candidates")
    video: Mapped[Video] = relationship()
    action: Mapped[ActionDefinition | None] = relationship()
    # A candidate has one independent decision per reviewer account.  API
    # responses project only the caller's own decision as ``annotation``.
    annotations: Mapped[list[Annotation]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", passive_deletes=True
    )


class Annotation(Base):
    """A human decision.  Existence of the row means the candidate was reviewed."""

    __tablename__ = "annotations"
    __table_args__ = (
        UniqueConstraint(
            "candidate_id", "reviewer_user_id", name="uq_annotation_candidate_reviewer"
        ),
        CheckConstraint(
            "verdict in ('true_positive', 'false_positive')", name="ck_verdict_allowed"
        ),
        CheckConstraint(
            "corrected_start_seconds is null or corrected_start_seconds >= 0",
            name="ck_annotation_corrected_start",
        ),
        CheckConstraint(
            "corrected_end_seconds is null or corrected_start_seconds is null "
            "or corrected_end_seconds > corrected_start_seconds",
            name="ck_annotation_corrected_end",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False
    )
    verdict: Mapped[Verdict] = mapped_column(_enum(Verdict, "verdict"), nullable=False)
    corrected_start_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    corrected_end_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reviewer: Mapped[str] = mapped_column(String(200), nullable=False, default="anonymous")
    #: The authenticated user who saved the current decision.  ``NULL`` for rows
    #: written before accounts existed, which the authorization matrix treats as
    #: unowned (docs/REVIEW_API_CONTRACT.md §4).  ``SET NULL`` on user deletion so
    #: a reviewed decision is never deleted along with its author, and a reused
    #: account id can never inherit somebody else's decisions.
    reviewer_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    #: Per-(candidate, reviewer) validator.  An annotator's stale tab can only
    #: collide with that same annotator's newer save; another reviewer writes a
    #: different row and never changes this counter.
    review_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    candidate: Mapped[Candidate] = relationship(back_populates="annotations")


class DatasetExport(Base):
    __tablename__ = "dataset_exports"
    __table_args__ = (
        CheckConstraint(
            "(project_id IS NULL) != (dataset_id IS NULL)",
            name="ck_export_exactly_one_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Exactly one scope is set: a legacy project or a dataset (all its searches).
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    format: Mapped[ExportFormat] = mapped_column(
        _enum(ExportFormat, "export_format"), nullable=False, default=ExportFormat.zip
    )
    status: Mapped[ExportStatus] = mapped_column(
        _enum(ExportStatus, "export_status"), nullable=False, default=ExportStatus.queued
    )
    include_unreviewed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # EXP-2: rejected (false_positive) candidates are left out unless asked for,
    # then exported as label_polarity "negative" with their clips.
    include_rejected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    job: Mapped[ProcessingJob | None] = relationship(back_populates="export", uselist=False)


class AnnotationClock(Base):
    """Monotonic review version per (candidate, reviewer) pair.

    Keeping the counter independent of the annotation row preserves optimistic
    concurrency across clear + recreate (no ABA): clearing deletes the row but
    advances the clock, so a stale tab holding an older ETag still gets 412.
    """

    __tablename__ = "annotation_clocks"
    __table_args__ = (
        UniqueConstraint("candidate_id", "reviewer_user_id", name="uq_annotation_clock_pair"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    review_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class PendingDeletion(Base):
    """A storage key that must be removed once its row was committed away.

    Deleting a video (or a project, action, export) commits the row removal first
    and only then unlinks the bytes.  A process that dies in that window leaves
    files no row can find again, because the only record of them was the row just
    deleted.  Each delete writes these intent rows in the *same* transaction as
    the row it removes, so "the row is gone" always implies "the cleanup is still
    queued"; a sweep drains the table.

    There is deliberately no unique constraint on ``storage_key``: the same key
    can be queued twice (a racing delete, a re-run sweep) and removing a missing
    file is a no-op, so duplicates are harmless while a unique constraint would
    force a savepoint to survive an ``IntegrityError``.
    """

    __tablename__ = "pending_deletions"

    id: Mapped[int] = mapped_column(primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    # Engine work dirs and feature caches are directories, not files.
    is_tree: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_pending_deletions_created_at", "created_at"),)


# --------------------------------------------------------------------------- #
# Identity and access (Sprint 3)
# --------------------------------------------------------------------------- #


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_user_email"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        _enum(UserRole, "user_role"), nullable=False, default=UserRole.annotator
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Oldest retained failure, followed by the remaining UTC timestamps in ISO format.
    # failed_login_count is how many of them were in the window at the last update.
    first_failed_login_at: Mapped[datetime | None] = mapped_column(LoginFailureTime, nullable=True)
    additional_failed_login_times: Mapped[list[str] | None] = mapped_column(LenientJSON)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class Invitation(Base):
    """Single-use, time-limited invitation; only the token hash is stored."""

    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_invitation_token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    role: Mapped[UserRole] = mapped_column(_enum(UserRole, "invitation_role"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_session_token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    #: Last authenticated request/refresh; drives the sliding inactivity timeout.
    last_activity_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )


class Dataset(Base):
    """A collection of videos owned by one or more Dataset Administrators."""

    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    @property
    def deletion_etag(self) -> str:
        """Bind a delete confirmation to this creation, even when SQLite recycles an ID."""
        return f'"dataset-{self.id}-{self.created_at.isoformat(timespec="microseconds")}"'


class DatasetMembership(Base):
    """Which users may see and annotate a dataset (roles remain global)."""

    __tablename__ = "dataset_memberships"
    __table_args__ = (
        UniqueConstraint("dataset_id", "user_id", name="uq_dataset_membership"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Search(Base):
    """A prompt run against a dataset, split into one SearchVideo per video."""

    __tablename__ = "searches"
    __table_args__ = (
        Index("ix_searches_dataset_status", "dataset_id", "status"),
        UniqueConstraint("idempotency_key", name="uq_search_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[SearchStatus] = mapped_column(
        _enum(SearchStatus, "search_status"), nullable=False, default=SearchStatus.queued
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Client-supplied Idempotency-Key, so a double click cannot launch the same
    # search twice.  Unlike processing_jobs this is not suffixed per video: the
    # Search row is the unit of de-duplication.
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Canonical snapshot of the request that created this search, so an
    # Idempotency-Key replay is compared against what was asked for rather than
    # against mutable state.  Comparing against ``search_videos`` (as an earlier
    # build did) meant deleting one selected video made the original request
    # stop matching itself.  Plain text JSON: the column is small and
    # write-once, and SQLite has no JSON type.
    request_scope_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class SearchVideo(Base):
    """One video's slice of a :class:`Search`, tying it to a processing job."""

    __tablename__ = "search_videos"
    __table_args__ = (
        UniqueConstraint("search_id", "video_id", name="uq_search_video"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int] = mapped_column(
        ForeignKey("searches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[SearchVideoStatus] = mapped_column(
        _enum(SearchVideoStatus, "search_video_status"),
        nullable=False,
        default=SearchVideoStatus.queued,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class PasswordResetToken(Base):
    """Single-use, time-limited password reset token; only the token hash is stored."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class OutboxEmailStatus(enum.StrEnum):
    pending = "pending"
    sending = "sending"
    failed = "failed"


class OutboxEmail(Base):
    """An email waiting for the worker to hand it to the configured mail server.

    The row is written in the same transaction as the invitation or reset token
    it announces, so a committed token always has its email queued, and a slow or
    unreachable mail server never fails the request. A delivered row is deleted.
    A row that runs out of attempts, or whose link expired first, keeps its
    metadata for the operator but loses its bodies, which hold a live link.
    """

    __tablename__ = "email_outbox"
    __table_args__ = (
        Index("ix_email_outbox_due", "status", "next_attempt_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # "invitation", "password_reset"; free text so a new kind needs no migration.
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    # Matches the invitation or reset record without duplicating the raw token.
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[OutboxEmailStatus] = mapped_column(
        _enum(OutboxEmailStatus, "outbox_email_status"),
        nullable=False,
        default=OutboxEmailStatus.pending,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    # Set just before the sender runs. The mail server may have the message from then
    # on, so an attempt abandoned after this is given up instead of sent again.
    transport_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # The link inside stops working at this time, so sending later is pointless.
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


# SQLite gives a new row the highest live rowid plus one, so deleting the newest
# dataset hands its video, job, search, candidate and annotation IDs to the next
# rows. A stale request or a deferred storage cleanup would then act on the
# replacement. AUTOINCREMENT never reuses an ID; PostgreSQL sequences never do.
# Existing SQLite databases are rebuilt by migration b7f3e1a9c5d2.
for _table in Base.metadata.tables.values():
    _table.dialect_kwargs["sqlite_autoincrement"] = True
