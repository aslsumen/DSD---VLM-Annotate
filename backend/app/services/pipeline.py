"""Job orchestration: enqueue, claim, execute candidate proposals and exports."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import stat
import tempfile
import zipfile
from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, func, inspect, or_, select, update
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from .. import job_stages
from ..adapters import (
    AdapterError,
    AdapterUnavailable,
    JobInterrupted,
    ProposalRequest,
    VLMAdapter,
)
from ..config import Settings, get_settings
from ..db import reserve_sqlite_writer
from ..errors import ApiError
from ..frames import frame_at, frame_edge, frame_span
from ..job_stages import StageRecorder
from ..models import (
    ActionDefinition,
    Annotation,
    Candidate,
    ClipStatus,
    Dataset,
    DatasetExport,
    ExportFormat,
    ExportStatus,
    JobKind,
    JobStatus,
    ProcessingJob,
    Project,
    Search,
    SearchStatus,
    SearchVideo,
    SearchVideoStatus,
    Verdict,
    Video,
    VideoStatus,
)
from ..validation import clamp_to_duration, preview_window
from .media import ClipExtractor, MediaError, MediaProbe
from .review import latest_annotation_id
from .storage import LocalStorage, StorageError, StorageLimitError
from .storage_gc import flush_pending_deletions, record_deletions

logger = logging.getLogger(__name__)

EXPORT_SCHEMA_VERSION = "1.2"
_INTERRUPTED_PREVIEW = "Preview extraction was interrupted. Use the source video."


# --------------------------------------------------------------------------- #
# Enqueue
# --------------------------------------------------------------------------- #


def engine_job_key(job_id: int) -> str:
    return f"engine/job-{job_id}"


def feature_cache_key(video_id: int) -> str:
    return f"engine/features/video-{video_id}"


def _now() -> datetime:
    return datetime.now(UTC)


def _format_byte_limit(value: int) -> str:
    """Human-readable byte limit for job error messages (``8589934592`` -> ``8 GiB``)."""
    for unit, size in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if value >= size and value % size == 0:
            return f"{value // size} {unit}"
    return f"{value} bytes"


def enqueue_candidate_job(
    session: Session,
    *,
    video: Video,
    action: ActionDefinition | None,
    adapter_name: str,
    params: dict[str, Any],
    idempotency_key: str | None,
    max_attempts: int,
) -> ProcessingJob:
    if action is not None and video.project_id != action.project_id:
        raise ApiError(409, "PROJECT_MISMATCH", "video and action belong to different projects")
    if video.status != VideoStatus.ready or not video.duration_seconds:
        raise ApiError(
            409,
            "VIDEO_NOT_READY",
            "video must be probed successfully before a processing job can start",
        )
    if idempotency_key:
        existing = session.scalar(
            select(ProcessingJob).where(ProcessingJob.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing
    job = ProcessingJob(
        kind=JobKind.candidate_proposal,
        status=JobStatus.queued,
        project_id=video.project_id,
        video_id=video.id,
        action_id=action.id if action is not None else None,
        adapter_name=adapter_name,
        params_json=json.dumps(params, sort_keys=True),
        max_attempts=max_attempts,
        idempotency_key=idempotency_key,
        available_at=_now(),
    )
    session.add(job)
    session.flush()
    return job


def _export_verdicts(*, include_rejected: bool, include_unreviewed: bool) -> set[Verdict | None]:
    """None represents a candidate with no saved reviewer decision."""
    allowed: set[Verdict | None] = {Verdict.true_positive}
    if include_rejected:
        allowed.add(Verdict.false_positive)
    if include_unreviewed:
        allowed.add(None)
    return allowed


def enqueue_export_job(
    session: Session,
    *,
    project: Project | None = None,
    dataset: Dataset | None = None,
    include_unreviewed: bool,
    max_attempts: int,
    format: ExportFormat | None = None,
    include_rejected: bool = False,
) -> tuple[DatasetExport, ProcessingJob]:
    """Queue an export of exactly one scope: a legacy ``project`` or a ``dataset``.

    Accepted candidates are always exported. Rejected ones (EXP-2) and unreviewed
    ones are added only when asked for, so an export never comes out empty.
    """
    if format is None:
        format = ExportFormat.zip
    if (project is None) == (dataset is None):
        raise ValueError("pass exactly one of project or dataset")
    scope = Video.dataset_id == dataset.id if dataset else Video.project_id == project.id
    noun = "dataset" if dataset else "project"
    # At most three values cross the database boundary. A missing annotation
    # counts as unreviewed only when there really is a candidate for it.
    available = set(
        session.scalars(
            select(Annotation.verdict)
            .select_from(Candidate)
            .join(Video, Candidate.video_id == Video.id)
            .outerjoin(Annotation, Annotation.id == latest_annotation_id())
            .where(scope)
            .distinct()
        )
    )
    if not available:
        raise ApiError(409, f"EMPTY_{noun.upper()}", f"this {noun} has no candidates to export")

    allowed = _export_verdicts(
        include_rejected=include_rejected, include_unreviewed=include_unreviewed
    )
    if available.isdisjoint(allowed):
        if available == {None}:
            raise ApiError(
                409,
                "NO_REVIEWED_CANDIDATES",
                "no reviewed candidates yet; review some or set include_unreviewed=true "
                "to export an explicitly unlabelled snapshot",
            )
        raise ApiError(
            409,
            "NO_ACCEPTED_CANDIDATES",
            "no candidates match the selected options; set include_rejected=true to export "
            "rejections as negatives, or accept some candidates first",
        )

    export = DatasetExport(
        project_id=project.id if project else None,
        dataset_id=dataset.id if dataset else None,
        include_unreviewed=include_unreviewed,
        include_rejected=include_rejected,
        format=format,
        status=ExportStatus.queued,
    )
    session.add(export)
    session.flush()
    job = ProcessingJob(
        kind=JobKind.dataset_export,
        status=JobStatus.queued,
        project_id=project.id if project else None,
        export_id=export.id,
        max_attempts=max_attempts,
        available_at=_now(),
    )
    session.add(job)
    session.flush()
    return export, job


# --------------------------------------------------------------------------- #
# Claim
# --------------------------------------------------------------------------- #


def claim_next_job(
    session: Session,
    now: datetime | None = None,
    kinds: Collection[JobKind] | None = None,
) -> ProcessingJob | None:
    """Atomically move one due job (of ``kinds``, default any) from queued to running.

    The conditional UPDATE is the concurrency guard: two workers racing on the
    same row produce a rowcount of 0 for the loser.  On PostgreSQL this can be
    upgraded to ``SELECT ... FOR UPDATE SKIP LOCKED``.
    """
    moment = now or _now()
    job_id = session.scalar(
        select(ProcessingJob.id)
        .where(
            ProcessingJob.status == JobStatus.queued,
            ProcessingJob.available_at <= moment,
            *([ProcessingJob.kind.in_(list(kinds))] if kinds is not None else []),
        )
        .order_by(ProcessingJob.available_at, ProcessingJob.id)
        .limit(1)
    )
    if job_id is None:
        return None
    result = session.execute(
        update(ProcessingJob)
        .where(ProcessingJob.id == job_id, ProcessingJob.status == JobStatus.queued)
        .values(
            status=JobStatus.running,
            started_at=moment,
            updated_at=moment,
            attempts=ProcessingJob.attempts + 1,
        )
    )
    job = session.get(ProcessingJob, job_id) if result.rowcount == 1 else None
    if job is not None:
        # ORM refresh/rollback must never turn this worker into a later claimant.
        inspect(job).info["worker_claim"] = (job.id, job.attempts, moment)
    session.commit()
    return job


# --------------------------------------------------------------------------- #
# Lease: a worker owns a job while status == running AND attempts == the value it
# claimed with (the fencing token).  Liveness is ProcessingJob.updated_at, touched by
# every progress commit and by the worker's heartbeat thread.  updated_at uses the
# worker's clock, so several worker hosts need synchronized clocks (NTP).
# --------------------------------------------------------------------------- #


def _owned(job_id: int, attempts: int) -> tuple[Any, ...]:
    return (
        ProcessingJob.id == job_id,
        ProcessingJob.status == JobStatus.running,
        ProcessingJob.attempts == attempts,
    )


def heartbeat(
    session: Session, job_id: int, attempts: int, *, started_at: datetime | None = None
) -> bool:
    """Touch updated_at if this worker still owns the job.  False means it no longer does."""
    guard = update(ProcessingJob).where(*_owned(job_id, attempts))
    if started_at is not None:
        guard = guard.where(ProcessingJob.started_at == started_at)
    result = session.execute(
        guard
        .values(updated_at=_now())
        .execution_options(synchronize_session=False)
    )
    session.commit()
    return result.rowcount == 1


def _fence(session: Session, job: ProcessingJob) -> None:
    """Assert ownership and take the row/write lock for the caller's upcoming commit.

    Deliberately does not commit: the caller's ORM writes and commit share this transaction,
    so the ownership check and the writes are atomic (SQLite write lock, Postgres row lock).
    """
    claim = inspect(job).info.get("worker_claim")
    if claim is None:
        claim = (job.id, job.attempts, job.started_at)
    job_id, attempts, started_at = claim
    result = session.execute(
        update(ProcessingJob)
        .where(*_owned(job_id, attempts), ProcessingJob.started_at == started_at)
        .values(updated_at=_now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        session.rollback()
        raise JobInterrupted(f"job {job_id} is no longer owned by this worker")


def _fail_export(session: Session, export_id: int | None, message: str) -> None:
    export = session.get(DatasetExport, export_id) if export_id else None
    if export is not None:
        export.status = ExportStatus.failed
        export.error_message = message[:2000]


def _fail_pending_previews(session: Session, job: ProcessingJob) -> None:
    """Only call after claiming the terminal transition under the job lock."""
    if job.kind == JobKind.candidate_proposal:
        session.execute(
            update(Candidate)
            .where(Candidate.job_id == job.id, Candidate.clip_status == ClipStatus.pending)
            .values(clip_status=ClipStatus.failed, clip_error=_INTERRUPTED_PREVIEW)
        )


def reap_stale_jobs(
    session: Session, stale_after_seconds: float, now: datetime | None = None
) -> int:
    """Requeue (or fail, when attempts are exhausted) running jobs whose worker went silent."""
    moment = now or _now()
    cutoff = moment - timedelta(seconds=stale_after_seconds)
    stale = session.scalars(
        select(ProcessingJob).where(
            ProcessingJob.status == JobStatus.running, ProcessingJob.updated_at < cutoff
        )
    ).all()
    reaped = 0
    for job in stale:
        exhausted = job.attempts >= job.max_attempts
        message = "worker stopped heart-beating; " + (
            "attempts exhausted" if exhausted else "requeued"
        )
        values: dict[str, Any] = {
            "error_code": "WORKER_LOST",
            "error_message": message,
            "updated_at": moment,
            "stages_json": job_stages.fold_live(job.stages_json, now=moment),
        }
        if exhausted:
            values.update(status=JobStatus.failed, finished_at=moment)
        else:
            values.update(
                status=JobStatus.queued,
                available_at=moment,
                progress=0.0,
                diagnostics_json="{}",
            )
        # Re-checking status/updated_at/attempts keeps two reapers (or a late heartbeat) from
        # double-acting on the same job.
        result = session.execute(
            update(ProcessingJob)
            .where(*_owned(job.id, job.attempts), ProcessingJob.updated_at < cutoff)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 1:
            if exhausted:
                _fail_pending_previews(session, job)
                if job.kind == JobKind.dataset_export:
                    _fail_export(session, job.export_id, message)
            # The bulk UPDATE ran with synchronize_session=False, so the ORM
            # instance is stale. Paint the new state in memory, then mirror it on
            # the SearchVideo row (a requeued job goes back to queued, not failed).
            job.status = JobStatus.failed if exhausted else JobStatus.queued
            job.error_message = message
            job.stages_json = values["stages_json"]
            if not exhausted:
                job.diagnostics_json = "{}"
            sv = _search_video_for_job(session, job)
            search_id = None
            if sv is not None:
                sv.status = (
                    SearchVideoStatus.failed if exhausted else SearchVideoStatus.queued
                )
                sv.error_message = message if exhausted else None
                search_id = sv.search_id
            reaped += 1
            logger.warning("job %s: %s", job.id, message)
        else:
            search_id = None
        session.commit()
        if search_id is not None:
            # Commit first, then derive: a worker may be finishing another video
            # of the same search right now, and an in-transaction derivation would
            # not see that row.
            _settle_search_status(session, search_id)
    return reaped


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #


def execute_job(
    session: Session,
    job_id: int,
    *,
    storage: LocalStorage,
    probe: MediaProbe,
    extractor: ClipExtractor,
    adapter: VLMAdapter | None,
    settings: Settings,
) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", "job disappeared before execution")
    # Fence *before* the first child write.  A job canceled or reclaimed between
    # the claim and this point already had its SearchVideo settled by the
    # canceller or the reaper; painting "running" here without checking ownership
    # would resurrect that row and hang its search in ``running`` for good.
    try:
        _fence(session, job)
        if job.kind == JobKind.candidate_proposal:
            # Each attempt owns job.diagnostics_json; clear any previous attempt's
            # counters atomically as execution starts so pre-adapter failures
            # cannot inherit stale telemetry.
            job.diagnostics_json = "{}"
        search_video = _search_video_for_job(session, job)
        search_id = None
        if search_video is not None:
            search_video.status = SearchVideoStatus.running
            search_video.error_message = None
            search_id = search_video.search_id
        session.commit()
        if search_id is not None:
            # Derive after the commit so a peer finishing another video of the
            # same search is visible here.
            _settle_search_status(session, search_id)
    except JobInterrupted:
        session.rollback()
        logger.info(
            "job %s no longer owned by this worker (canceled or reclaimed); not started",
            job_id,
        )
        return job
    attempts, started_at = job.attempts, job.started_at
    inspect(job).info.pop(_ATTEMPT_DIAGNOSTICS, None)
    try:
        try:
            if job.kind == JobKind.candidate_proposal:
                if adapter is None:
                    raise AdapterUnavailable("no adapter resolved for this job")
                _run_candidate_job(
                    session,
                    job,
                    storage=storage,
                    probe=probe,
                    extractor=extractor,
                    adapter=adapter,
                    settings=settings,
                )
            elif job.kind == JobKind.dataset_export:
                _run_export_job(
                    session,
                    job,
                    storage=storage,
                    probe=probe,
                    settings=settings,
                    extractor=extractor,
                )
            else:  # pragma: no cover - enum guard
                raise ApiError(500, "UNKNOWN_JOB_KIND", f"unknown job kind {job.kind}")
            # Job and child row land in the SAME transaction: a crash between the
            # two would otherwise leave a succeeded job whose SearchVideo is still
            # "running", i.e. a search that never finishes.
            _finish(session, job, JobStatus.succeeded, commit=False)
            search_video = _search_video_for_job(session, job)
            if search_video is not None:
                search_video.status = SearchVideoStatus.done
                search_video.error_message = None
            session.commit()
            if search_video is not None:
                # Derive the aggregate only now that this row is visible to peers.
                _settle_search_status(session, search_video.search_id)
        except JobInterrupted:
            raise  # must not reach the generic handler below
        except (AdapterError, MediaError) as exc:
            _record_failure(
                session,
                job,
                exc.code,
                exc,
                settings=settings,
                retryable=getattr(exc, "retryable", True),
                diagnostics=inspect(job).info.get(_ATTEMPT_DIAGNOSTICS),
                commit=False,
            )
            _commit_with_search_video(session, job)
        except StorageError as exc:
            # StorageError has no ``code`` attribute: reaching for ``exc.code``
            # here used to raise AttributeError and lose the real failure.
            # Both subclasses are deterministic (an unsafe key, or a stream over
            # the configured limit), so a retry would fail the same way.
            if isinstance(exc, StorageLimitError):
                code = "EXPORT_TOO_LARGE"
                message = (
                    "The export archive exceeds the configured limit of "
                    f"{_format_byte_limit(settings.max_export_bytes)}. Reduce the number of "
                    "candidates or shorten corrected intervals, or raise "
                    "VLM_MAX_EXPORT_BYTES."
                )
            else:
                code = "STORAGE_ERROR"
                message = str(exc)
            _record_failure(
                session,
                job,
                code,
                exc,
                settings=settings,
                retryable=False,
                message=message,
                commit=False,
            )
            _commit_with_search_video(session, job)
        except ApiError as exc:
            _record_failure(
                session,
                job,
                exc.code,
                exc,
                settings=settings,
                retryable=False,
                diagnostics=inspect(job).info.get(_ATTEMPT_DIAGNOSTICS),
                commit=False,
            )
            _commit_with_search_video(session, job)
        except SQLAlchemyError as exc:
            # A statement failure (foreign key, constraint, disk) leaves the
            # session unusable: every later statement raises PendingRollbackError,
            # so the job kept its "running" status and the search never settled.
            # Roll back first, then re-read the row to see whether we still own it.
            attempt_diagnostics = inspect(job).info.get(_ATTEMPT_DIAGNOSTICS)
            logger.warning(
                "job %s hit a database error; rolling back and failing it",
                job_id,
                exc_info=exc,
            )
            session.rollback()
            current = session.get(ProcessingJob, job_id)
            if (
                current is None
                or current.status != JobStatus.running
                or current.attempts != attempts
                or current.started_at != started_at
            ):
                # Deleted (its video went away) or taken over by another worker.
                return current if current is not None else job
            _record_failure(
                session,
                current,
                "JOB_FAILED",
                exc,
                settings=settings,
                retryable=True,
                diagnostics=attempt_diagnostics,
                commit=False,
            )
            _commit_with_search_video(session, current)
            return current
        except Exception as exc:
            logger.exception("unexpected job failure", extra={"job_id": job_id})
            _record_failure(
                session,
                job,
                "JOB_FAILED",
                exc,
                settings=settings,
                retryable=True,
                diagnostics=inspect(job).info.get(_ATTEMPT_DIAGNOSTICS),
                commit=False,
            )
            _commit_with_search_video(session, job)
    except JobInterrupted:
        # Also reached from inside _record_failure.  Leave the row to its new owner/canceler.
        session.rollback()
        logger.info(
            "job %s no longer owned by this worker (canceled or reclaimed); result dropped",
            job_id,
        )
    return job


_STAGE_RECORDER = "stage_recorder"
_ATTEMPT_DIAGNOSTICS = "attempt_diagnostics"


def _recorder(job: ProcessingJob) -> StageRecorder | None:
    return inspect(job).info.get(_STAGE_RECORDER)


def _is_busy(exc: OperationalError) -> bool:
    """True only for a SQLite busy/locked error; other OperationalErrors are real failures."""
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _set_progress(
    session: Session, job: ProcessingJob, value: float, *, stage_write_optional: bool = False
) -> None:
    """Fence, then write float progress and stage detail in one commit.

    ``stage_write_optional`` tolerates only a busy/locked database commit inside the
    progress write: the stage detail is retried at the next write, while other
    OperationalErrors and fence failures propagate.
    """
    recorder = _recorder(job)
    payload = recorder.take_payload() if recorder is not None else None
    _fence(session, job)
    job.progress = round(min(1.0, max(0.0, value)), 3)
    job.updated_at = _now()
    if payload is not None:
        job.stages_json = payload
    try:
        session.commit()
    except OperationalError as exc:
        if (
            payload is None
            or not stage_write_optional
            or recorder is None
            or not _is_busy(exc)
        ):
            raise
        logger.warning("job %s: stage detail not written (database busy)", job.id, exc_info=True)
        session.rollback()
        recorder.mark_unwritten()
        _fence(session, job)
        job.progress = round(min(1.0, max(0.0, value)), 3)
        job.updated_at = _now()
        session.commit()


def _flush_stages(session: Session, job: ProcessingJob) -> None:
    """Write the stage detail now (a stage transition).

    Fence errors propagate so a cancel stops the job; only busy/locked database
    errors are tolerated and the detail is retried at the next commit.
    """
    recorder = _recorder(job)
    payload = recorder.take_payload() if recorder is not None else None
    if payload is None:
        return
    try:
        _fence(session, job)
        job.stages_json = payload
        session.commit()
    except OperationalError as exc:
        if not _is_busy(exc):
            raise
        logger.warning("job %s: stage detail not written (database busy)", job.id, exc_info=True)
        session.rollback()
        if recorder is not None:
            recorder.mark_unwritten()


def _interrupted_stages(job: ProcessingJob) -> str | None:
    """Stage JSON for a job whose attempt stopped (failure, requeue, cancel): nothing stays live."""
    recorder = _recorder(job)
    if recorder is not None and recorder.attempt == job.attempts:
        recorder.interrupted()
        return recorder.snapshot()
    return job_stages.fold_live(job.stages_json)


def _queued_seconds(job: ProcessingJob) -> float | None:
    """How long the job waited: from when it became claimable (available_at is reset on every enqueue,
    requeue and retry, so created_at would count earlier attempts) to this claim."""
    if job.started_at is None or job.available_at is None:
        return None
    return (job.started_at - job.available_at).total_seconds()


def _on_engine_stage(
    session: Session, job: ProcessingJob, recorder: StageRecorder, event: Any
) -> None:
    """Engine stage event. Raises JobInterrupted from the fence when the job was canceled or reclaimed."""
    if recorder.on_engine(event):
        _flush_stages(session, job)


def _strict_int(mapping: dict[str, Any], key: str) -> int | None:
    value = mapping.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _build_candidate_diagnostics(
    adapter: VLMAdapter,
    *,
    provider_raw_count: int,
    adapter_validated_count: int,
    worker_ranked_count: int,
) -> dict[str, Any]:
    adapter_diagnostics = getattr(adapter, "last_diagnostics", {})
    if not isinstance(adapter_diagnostics, dict):
        adapter_diagnostics = {}
    token_usage = adapter_diagnostics.get("token_usage")
    diagnostics: dict[str, Any] = {
        "provider_raw_count": provider_raw_count,
        "adapter_validated_count": adapter_validated_count,
        "worker_ranked_count": worker_ranked_count,
        "exhaustive": bool(getattr(adapter, "exhaustive", False)),
        "adapter_name": getattr(adapter, "name", None),
        "adapter_batches": adapter_diagnostics.get("adapter_batches"),
        "provider_requests": adapter_diagnostics.get("provider_requests"),
        "token_usage": token_usage if isinstance(token_usage, dict) else {},
    }
    succeeded_batches = _strict_int(adapter_diagnostics, "succeeded_batches")
    if succeeded_batches is not None:
        diagnostics["succeeded_batches"] = succeeded_batches
    rate_limit_retries = _strict_int(adapter_diagnostics, "rate_limit_retries")
    if rate_limit_retries is not None:
        diagnostics["rate_limit_retries"] = rate_limit_retries
    return diagnostics


def _snapshot_failure_diagnostics(adapter: VLMAdapter) -> dict[str, Any] | None:
    """Capture best-effort telemetry when adapter execution fails before ranking."""
    adapter_diagnostics = getattr(adapter, "last_diagnostics", None)
    if not isinstance(adapter_diagnostics, dict) or not adapter_diagnostics:
        return None
    try:
        provider_raw_count = int(adapter_diagnostics.get("provider_raw_count", 0) or 0)
    except (TypeError, ValueError):
        provider_raw_count = 0
    try:
        adapter_validated_count = int(adapter_diagnostics.get("adapter_validated_count", 0) or 0)
    except (TypeError, ValueError):
        adapter_validated_count = 0
    return _build_candidate_diagnostics(
        adapter,
        provider_raw_count=provider_raw_count,
        adapter_validated_count=adapter_validated_count,
        worker_ranked_count=0,
    )


def _record_candidate_diagnostics(
    job: ProcessingJob,
    adapter: VLMAdapter,
    proposals: list[Any],
    created: list[Candidate],
) -> dict[str, Any]:
    """Persist boundary counters owned by the job's latest attempt.

    provider_raw_count: events returned by the model/provider before any adapter filter.
    adapter_validated_count: events retained after normalization/duration checks.
    worker_ranked_count: candidates the worker actually ranked and persisted.
    """
    adapter_diagnostics = getattr(adapter, "last_diagnostics", {})
    if not isinstance(adapter_diagnostics, dict):
        adapter_diagnostics = {}
    provider_raw_count = int(adapter_diagnostics.get("provider_raw_count", len(proposals)) or 0)
    adapter_validated_count = int(
        adapter_diagnostics.get("adapter_validated_count", len(proposals)) or 0
    )
    worker_ranked_count = len(created)
    diagnostics = _build_candidate_diagnostics(
        adapter,
        provider_raw_count=provider_raw_count,
        adapter_validated_count=adapter_validated_count,
        worker_ranked_count=worker_ranked_count,
    )
    # Keep the adapter's last diagnostics consistent for callers/tests that inspect it.
    adapter_diagnostics["worker_ranked_count"] = worker_ranked_count
    job.diagnostics_json = json.dumps(diagnostics, sort_keys=True, separators=(",", ":"))
    logger.info(
        "candidate_proposal_diagnostics job_id=%s adapter=%s provider_raw_count=%d "
        "adapter_validated_count=%d worker_ranked_count=%d succeeded_batches=%s "
        "provider_requests=%s rate_limit_retries=%s token_usage=%s",
        job.id,
        diagnostics["adapter_name"],
        provider_raw_count,
        adapter_validated_count,
        worker_ranked_count,
        diagnostics.get("succeeded_batches"),
        diagnostics["provider_requests"],
        diagnostics.get("rate_limit_retries"),
        diagnostics["token_usage"],
        extra={"candidate_diagnostics": diagnostics},
    )
    return diagnostics


def _interval_key(start: float, end: float) -> tuple[float, float]:
    """Two predictions are the same when their bounds match to the millisecond."""
    return round(start, 3), round(end, 3)


def _preview_available(storage: LocalStorage, candidate: Candidate) -> bool:
    """A missing file is recoverable. Let transient I/O errors abort the swap."""
    if candidate.clip_status != ClipStatus.ready or not candidate.clip_storage_key:
        return False
    try:
        info = storage.path_for(candidate.clip_storage_key).stat()
    except (FileNotFoundError, NotADirectoryError, StorageError):
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0


def _reset_clip(session: Session, candidate: Candidate) -> None:
    record_deletions(session, keys=[candidate.clip_storage_key], reason="superseded")
    candidate.clip_storage_key = None
    candidate.clip_status = ClipStatus.pending
    candidate.clip_error = None


def _drop_unreviewed(session: Session, rows: Sequence[Candidate]) -> list[Candidate]:
    """Delete the rows nobody reviewed, with their clips, and return the others.

    The caller holds the row locks. A concurrent review therefore either committed
    before this read, and its row is kept, or finds the candidate gone.
    """
    if not rows:
        return []
    decided = set(
        session.scalars(
            select(Annotation.candidate_id)
            .join(Candidate, Candidate.id == Annotation.candidate_id)
            .where(Candidate.job_id.in_({row.job_id for row in rows}))
        )
    )
    dropped = [row for row in rows if row.id not in decided]
    record_deletions(
        session, keys=[row.clip_storage_key for row in dropped], reason="superseded"
    )
    for row in dropped:
        session.delete(row)
    session.flush()
    return [row for row in rows if row.id in decided]


def supersede_candidates(
    session: Session,
    *,
    search_id: int,
    video_id: int,
    job_id: int,
    repair_storage: LocalStorage | None = None,
) -> int:
    """Leave ``job_id`` as the only owner of a video's candidates in a search.

    A search retry installs a new job, but the interrupted one may already have
    written candidates. Those nobody reviewed are deleted: the new attempt predicts
    again. Reviewed ones move to the new job with their id, decisions and ETags, so
    human work is never lost. An unreviewed copy that the new job already wrote is
    dropped in favour of the reviewed row. Only historical repairs pass storage:
    a live retry checks and cuts its own previews in the worker.
    Returns the number of rows that belonged to another job without committing.
    """
    session.flush()
    rows = session.scalars(
        select(Candidate)
        .where(Candidate.search_id == search_id, Candidate.video_id == video_id)
        .order_by(Candidate.job_id, Candidate.rank)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    stale = [row for row in rows if row.job_id != job_id]
    current = [row for row in rows if row.job_id == job_id]
    moved = _drop_unreviewed(session, stale)
    if not moved:
        return len(stale)
    decided = set(
        session.scalars(
            select(Annotation.candidate_id).where(
                Annotation.candidate_id.in_(select(Candidate.id).where(Candidate.job_id == job_id))
            )
        )
    )
    copies = {
        _interval_key(row.start_seconds, row.end_seconds): row
        for row in current
        if row.id not in decided
    }
    next_rank = max((row.rank for row in current), default=0) + 1
    for row in moved:
        if (
            repair_storage is not None
            and row.clip_status == ClipStatus.ready
            and not _preview_available(repair_storage, row)
        ):
            _reset_clip(session, row)
        copy = copies.pop(_interval_key(row.start_seconds, row.end_seconds), None)
        if copy is None:
            rank, next_rank = next_rank, next_rank + 1
        else:
            rank = copy.rank
            # Keep the human decision and its ID, but use the current prediction
            # just as a live retry does for an exact match.
            row.score = copy.score
            row.model_notes = copy.model_notes
            row.proposal_job_id = copy.proposal_job_id
            row.proposal_adapter_name = copy.proposal_adapter_name
            row.proposal_adapter_version = copy.proposal_adapter_version
            if (
                repair_storage is not None
                and row.clip_status != ClipStatus.ready
                and _preview_available(repair_storage, copy)
            ):
                row.clip_storage_key, row.clip_status = copy.clip_storage_key, copy.clip_status
                row.clip_error = None
                row.preview_start_seconds = copy.preview_start_seconds
                row.preview_end_seconds = copy.preview_end_seconds
            else:
                record_deletions(session, keys=[copy.clip_storage_key], reason="superseded")
            session.delete(copy)
            session.flush()  # releases the rank before the reviewed row takes it
        if repair_storage is not None and row.clip_status == ClipStatus.pending:
            # Historical repair runs after extraction has stopped. A live
            # replacement instead picks these rows up in its preview loop.
            row.clip_status = ClipStatus.failed
            row.clip_error = _INTERRUPTED_PREVIEW
        row.job_id, row.rank = job_id, rank
        session.flush()
    return len(stale)


def _run_candidate_job(
    session: Session,
    job: ProcessingJob,
    *,
    storage: LocalStorage,
    probe: MediaProbe,
    extractor: ClipExtractor,
    adapter: VLMAdapter,
    settings: Settings,
) -> None:
    video = session.get(Video, job.video_id) if job.video_id else None
    action = session.get(ActionDefinition, job.action_id) if job.action_id else None
    if video is None:
        raise ApiError(409, "JOB_PRECONDITION_FAILED", "video no longer exists")
    # Search-driven jobs (action is None) carry their prompt on the parent Search
    # linked through SearchVideo.job_id.
    search_video: SearchVideo | None = None
    search: Search | None = None
    if action is None:
        search_video = session.scalar(
            select(SearchVideo).where(SearchVideo.job_id == job.id)
        )
        search = (
            session.get(Search, search_video.search_id)
            if search_video is not None
            else None
        )
        if search is None:
            raise ApiError(
                409, "JOB_PRECONDITION_FAILED", "search no longer exists for this job"
            )
        action_text = search.prompt
    else:
        action_text = action.description
    if not video.duration_seconds:
        metadata = probe.probe(storage.path_for(video.storage_key))
        video.duration_seconds = metadata.duration_seconds
        video.width = metadata.width
        video.height = metadata.height
        video.fps = metadata.fps
        video.frame_count = metadata.frame_count
        video.status = VideoStatus.ready

    duration = float(video.duration_seconds)
    job.adapter_version = adapter.version
    recorder = StageRecorder(
        attempt=job.attempts,
        staged=bool(getattr(adapter, "staged", False)),
        queued_seconds=_queued_seconds(job),
    )
    inspect(job).info[_STAGE_RECORDER] = recorder
    # The engine is ~95% of wall time, so it owns most of the bar: engine 0.05-0.85, rows 0.88, clips to 0.99.
    _set_progress(session, job, 0.05)

    job_id, video_id = job.id, video.id
    request = ProposalRequest(
        video_path=storage.path_for(video.storage_key),
        duration_seconds=duration,
        action_text=action_text,
        max_candidates=settings.max_candidates_per_job,
        min_duration_seconds=settings.candidate_min_duration_seconds,
        max_duration_seconds=settings.candidate_max_duration_seconds,
        params=json.loads(job.params_json or "{}"),
        # Stable per job id so a resumable engine can pick up where a failed attempt stopped.
        work_dir=storage.path_for(engine_job_key(job_id)),
        feature_cache_dir=storage.path_for(feature_cache_key(video_id)),
        progress=lambda fraction: _set_progress(
            session, job, 0.05 + 0.80 * fraction, stage_write_optional=True
        ),
        on_stage=lambda event: _on_engine_stage(session, job, recorder, event),
    )
    try:
        proposals = adapter.propose(request)
    except Exception as exc:
        if request.video_path.is_file():
            if not isinstance(exc, JobInterrupted):
                inspect(job).info[_ATTEMPT_DIAGNOSTICS] = _snapshot_failure_diagnostics(adapter)
            raise
        proposals = []
    if not request.video_path.is_file():
        # A late adapter can recreate these paths after the video delete committed.
        session.rollback()
        keys = [engine_job_key(job_id), feature_cache_key(video_id)]
        record_deletions(session, keys=keys, reason="video", is_tree=True)
        session.commit()
        flush_pending_deletions(session, storage, keys=keys)
        raise JobInterrupted("source video deleted during inference")
    # Exhaustive adapters report every occurrence they find; none means "does not occur".
    exhaustive = getattr(adapter, "exhaustive", False)
    if not proposals and not exhaustive:
        inspect(job).info[_ATTEMPT_DIAGNOSTICS] = _snapshot_failure_diagnostics(adapter)
        raise AdapterError("adapter returned zero candidate intervals")

    # The engine export is done; writing the candidate rows is the rest of finalizing.
    recorder.open_stage("finalizing")
    _set_progress(session, job, 0.85)

    # Retries must be idempotent: replace what a previous attempt left, in one
    # transaction. Reviewed rows stay, and the same prediction reuses its row.
    _fence(session, job)
    # A Python error (e.g. invalid model diagnostics) must roll back temporary
    # ranks, new rows and deletion intents before the failure handler commits.
    with session.begin_nested():
        reviewed = _drop_unreviewed(
            session,
            session.scalars(
                select(Candidate)
                .where(Candidate.job_id == job.id)
                .order_by(Candidate.rank)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all(),
        )
        # Free the ranks: (job_id, rank) is unique and the rows are renumbered below.
        for candidate in reviewed:
            candidate.rank = -candidate.id
        session.flush()
        kept = {_interval_key(row.start_seconds, row.end_seconds): row for row in reviewed}

        if exhaustive:  # keep everything, likely ones first for reviewers
            ordered = sorted(proposals, key=lambda p: (-p.score, p.start_seconds))
        else:
            ordered = sorted(proposals, key=lambda p: (p.start_seconds, p.end_seconds))
            ordered = ordered[: settings.max_candidates_per_job]
        created: list[Candidate] = []
        for rank, proposal in enumerate(ordered, start=1):
            start, end = clamp_to_duration(
                min(proposal.start_seconds, duration),
                min(proposal.end_seconds, duration),
                duration,
                min_duration=max(0.5, settings.candidate_min_duration_seconds / 2),
            )
            notes = proposal.notes
            if abs(start - proposal.start_seconds) > 1e-6 or abs(end - proposal.end_seconds) > 1e-6:
                notes = (
                    f"{notes} [clamped from {proposal.start_seconds:.3f}-{proposal.end_seconds:.3f}s]"
                ).strip()
            try:
                preview_start, preview_end = preview_window(
                    start,
                    end,
                    duration,
                    padding=settings.clip_padding_seconds,
                    max_length=settings.clip_max_duration_seconds,
                )
            except ValueError:
                preview_start, preview_end = start, end
            candidate = kept.pop(_interval_key(start, end), None)
            if candidate is None:
                candidate = Candidate(
                    job_id=job.id,
                    search_id=search.id if search is not None else None,
                    video_id=video.id,
                    action_id=action.id if action is not None else None,
                    start_seconds=start,
                    end_seconds=end,
                    clip_status=ClipStatus.pending,
                )
                session.add(candidate)
            elif (candidate.preview_start_seconds, candidate.preview_end_seconds) != (
                preview_start,
                preview_end,
            ):
                _reset_clip(session, candidate)
            candidate.preview_start_seconds = preview_start
            candidate.preview_end_seconds = preview_end
            candidate.rank = rank
            candidate.proposal_job_id = job.id
            candidate.proposal_adapter_name = job.adapter_name
            candidate.proposal_adapter_version = job.adapter_version
            candidate.score = round(float(proposal.score), 4)
            candidate.model_notes = notes or ""
            created.append(candidate)
        _record_candidate_diagnostics(job, adapter, proposals, created)
        # This attempt did not predict these again, but somebody reviewed them.
        leftover = [row for row in reviewed if row.rank < 0]
        for rank, candidate in enumerate(leftover, start=len(created) + 1):
            candidate.rank = rank
        session.flush()
        # A kept row may already have its preview, or be missing the one its interrupted
        # attempt never cut.
        to_cut = []
        for row in (*created, *leftover):
            if not _preview_available(storage, row):
                if row.clip_status != ClipStatus.pending:
                    _reset_clip(session, row)
                to_cut.append(row)
        recorder.open_stage("clips", total=len(to_cut))
    _set_progress(session, job, 0.88)

    failures = 0
    for index, candidate in enumerate(to_cut, start=1):
        # Fence *before* writing the clip.  The old order extracted first and
        # fenced only at the bottom of the loop, so a job whose video was deleted
        # while the extractor was paused still wrote its file — a file no row
        # referenced, because the delete had already collected the candidates.
        _set_progress(session, job, 0.88 + 0.11 * (index - 1) / len(to_cut))
        candidate_id, created_at = candidate.id, candidate.created_at
        clip_key = f"clips/{candidate_id}-{uuid4().hex}.mp4"
        try:
            destination = storage.path_for(clip_key)
            extractor.extract(
                storage.path_for(video.storage_key),
                destination,
                candidate.preview_start_seconds,
                candidate.preview_end_seconds,
            )
            try:
                _fence(session, job)
            except JobInterrupted:
                storage.delete(clip_key)
                raise
            still_ours = session.scalar(
                select(func.count(Candidate.id)).where(
                    Candidate.id == candidate_id, Candidate.created_at == created_at
                )
            )
            if not still_ours:
                # The video went away while the extractor ran: drop the bytes it
                # just wrote instead of leaving an unreferenced clip behind.
                storage.delete(clip_key)
                raise JobInterrupted(
                    "the video was deleted while its preview clip was extracted"
                )
            candidate.clip_storage_key = clip_key
            candidate.clip_status = ClipStatus.ready
            candidate.clip_error = None
        except (MediaError, StorageError) as exc:
            failures += 1
            candidate.clip_status = ClipStatus.failed
            # MediaError carries ``code``; StorageError does not.
            candidate.clip_error = f"{getattr(exc, 'code', 'STORAGE_ERROR')}: {exc}"
            logger.warning("clip extraction failed for candidate %s: %s", candidate.id, exc)
        recorder.update(done=index, processed=index - failures, failed=failures)
        _set_progress(session, job, 0.88 + 0.11 * index / len(to_cut))
    recorder.finish()
    job.stages_json = recorder.snapshot()  # rides the _finish commit of execute_job

    if failures:
        job.error_code = "CLIP_EXTRACTION_PARTIAL"
        job.error_message = (
            f"{failures}/{len(to_cut)} preview clips could not be extracted; "
            "candidates remain reviewable with the source video player."
        )
    else:
        job.error_code = None
        job.error_message = None


def _run_export_job(
    session: Session,
    job: ProcessingJob,
    *,
    storage: LocalStorage,
    probe: MediaProbe,
    settings: Settings,
    extractor: ClipExtractor,
) -> None:
    export = session.get(DatasetExport, job.export_id) if job.export_id else None
    if export is None:
        raise ApiError(409, "JOB_PRECONDITION_FAILED", "export record no longer exists")
    scope: Project | Dataset | None
    if export.dataset_id is not None:
        scope = session.get(Dataset, export.dataset_id)
        scope_filter = Video.dataset_id == export.dataset_id
    else:
        scope = session.get(Project, export.project_id)
        scope_filter = Video.project_id == export.project_id
    if scope is None:
        raise ApiError(409, "JOB_PRECONDITION_FAILED", "export scope no longer exists")

    export.status = ExportStatus.running
    _set_progress(session, job, 0.1)

    # Decisions can change after enqueueing. Select the latest saved row and
    # reviewer count in the same snapshot as the candidates. A future verifier
    # should replace latest_annotation_id in both preflight and execution.
    review_count = (
        select(func.count(Annotation.id))
        .where(Annotation.candidate_id == Candidate.id)
        .correlate(Candidate)
        .scalar_subquery()
    )
    candidate_rows = session.execute(
        select(Candidate, Video, ActionDefinition, Search, Annotation, review_count)
        .select_from(Candidate)
        .join(Video, Candidate.video_id == Video.id)
        .outerjoin(ActionDefinition, Candidate.action_id == ActionDefinition.id)
        .outerjoin(Search, Candidate.search_id == Search.id)
        .outerjoin(Annotation, Annotation.id == latest_annotation_id())
        .where(scope_filter)
        .order_by(Video.id, Candidate.start_seconds, Candidate.rank, Candidate.id)
    ).all()
    allowed = _export_verdicts(
        include_rejected=export.include_rejected, include_unreviewed=export.include_unreviewed
    )
    source_keys: dict[int, str] = {}
    items: list[dict[str, Any]] = []
    for candidate, video, action, search, annotation, annotation_count in candidate_rows:
        if (annotation.verdict if annotation else None) not in allowed:
            continue
        corrected = None
        final_start, final_end = candidate.start_seconds, candidate.end_seconds
        if annotation and annotation.corrected_start_seconds is not None:
            corrected = {
                "start_seconds": annotation.corrected_start_seconds,
                "end_seconds": annotation.corrected_end_seconds,
            }
            final_start, final_end = (
                annotation.corrected_start_seconds,
                annotation.corrected_end_seconds,
            )
        final_frames = _final_frames(video, final_start, final_end)
        clip_start, clip_end = final_start, final_end
        if final_frames is not None:
            # The clip holds exactly these frames, so its window is their frame edges.
            clip_start = frame_edge(final_frames[0], video.fps)
            clip_end = frame_edge(final_frames[1] + 1, video.fps)
        source_keys[candidate.id] = video.storage_key
        action_obj = (
            {
                "id": action.id,
                "name": action.name,
                "description": action.description,
            }
            if action
            else None
        )
        search_obj = (
            {"id": search.id, "title": search.title, "prompt": search.prompt}
            if search and export.dataset_id is not None
            else None
        )
        action_label, action_label_source = _action_label(action_obj, search_obj)
        items.append(
            {
                "candidate_id": candidate.id,
                "verdict": annotation.verdict.value if annotation else "unreviewed",
                "review_state": "reviewed" if annotation is not None else "unreviewed",
                # false_positive decisions are negative examples; their clips stay in
                # the archive so training/evaluation can use them as hard negatives.
                "label_polarity": _label_polarity(
                    annotation.verdict.value if annotation else "unreviewed"
                ),
                # Number of independent reviewer decisions on this candidate.
                # It is a count only: reviewer ids/names are never exported.
                "annotation_count": annotation_count,
                "video": {
                    "id": video.id,
                    "original_filename": video.original_filename,
                    "duration_seconds": video.duration_seconds,
                    "fps": video.fps,
                    "frame_count": video.frame_count if final_frames is not None else None,
                    "checksum_sha256": video.checksum_sha256,
                },
                # One canonical label for this item, shared by manifest.json,
                # labels.csv, openlabel.json and the ML formats.  A dataset
                # search's short name and its (possibly refined) prompt are
                # distinct fields: the label is never the two concatenated,
                # and the prompt is never emitted a second time as the label.
                "action_name": action_label,
                "action_name_source": action_label_source,
                "action": action_obj,
                "search": search_obj,
                "job": {
                    "id": candidate.proposal_job_id,
                    "adapter_name": candidate.proposal_adapter_name,
                    "adapter_version": candidate.proposal_adapter_version,
                },
                "proposal": {
                    "start_seconds": candidate.start_seconds,
                    "end_seconds": candidate.end_seconds,
                    "score": candidate.score,
                },
                "preview": {
                    "start_seconds": candidate.preview_start_seconds,
                    "end_seconds": candidate.preview_end_seconds,
                },
                "corrected": corrected,
                "final": {
                    "start_seconds": final_start,
                    "end_seconds": final_end,
                    # 0-based, both inclusive; null unless the video is frame-accurate.
                    "start_frame": final_frames[0] if final_frames else None,
                    "end_frame": final_frames[1] if final_frames else None,
                },
                # Filled in by the cutting loop below: the clip is cut at `final`.
                "clip": {
                    "file": None,
                    "status": "failed",
                    "start_seconds": clip_start,
                    "end_seconds": clip_end,
                },
                "note": annotation.note if annotation else "",
                "reviewed_at": annotation.updated_at.isoformat() if annotation else None,
                "provenance": {
                    "adapter": candidate.proposal_adapter_name,
                    "adapter_version": candidate.proposal_adapter_version,
                    "mock": candidate.proposal_adapter_name == "mock",
                    "proposal_clamped": "clamped from" in candidate.model_notes,
                },
            }
        )

    if not items:
        # ApiError is terminal: no automatic retry and no empty ZIP on disk.
        raise ApiError(
            409,
            "NO_EXPORTABLE_CANDIDATES",
            "No candidates match the export options anymore. Check the latest reviews "
            "and create a new export.",
        )

    with tempfile.TemporaryDirectory(dir=storage.root) as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / "dataset.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            # Cut each clip at its final interval (no padding, no preview cap) and move it
            # into the archive straight away, so at most one clip sits in the temp dir.
            for index, item in enumerate(items):
                _set_progress(session, job, 0.1 + 0.7 * index / len(items))
                _cut_export_clip(
                    item, archive, tmp_path, storage, extractor, source_keys, probe=probe
                )

            exported_at = _now().isoformat()
            manifest = {
                "schema_version": EXPORT_SCHEMA_VERSION,
                "exported_at": exported_at,
                **(
                    {"dataset": {"id": scope.id, "name": scope.name}}
                    if export.dataset_id is not None
                    else {"project": {"id": scope.id, "name": scope.name}}
                ),
                "units": "seconds, source-video-relative, half-open [start, end)",
                "include_unreviewed": export.include_unreviewed,
                "include_rejected": export.include_rejected,
                "export_format": export.format.value,
                "label_polarity_policy": (
                    "true_positive=positive; false_positive=negative; unreviewed=unreviewed"
                ),
                "annotation_policy": (
                    "latest saved annotation per candidate by reviewed_at "
                    "(tie-break highest annotation id); annotation_count is per item"
                ),
                "item_count": len(items),
                "items": items,
            }

            archive.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
            archive.writestr("labels.csv", _labels_csv(items))
            archive.writestr(
                "openlabel.json",
                json.dumps(
                    _openlabel_document(scope, items, exported_at), indent=2, ensure_ascii=False
                ),
            )
            archive.writestr("README.txt", _export_readme(scope, items, export.include_rejected))
            if export.format == ExportFormat.activitynet:
                archive.writestr(
                    "activitynet.json",
                    json.dumps(
                        _activitynet_document(scope, items, exported_at),
                        indent=2,
                        ensure_ascii=False,
                    ),
                )
            if export.format == ExportFormat.thumos:
                archive.writestr("thumos.csv", _thumos_csv(items))
            _set_progress(session, job, 0.8)
        with archive_path.open("rb") as stream:
            stored = storage.save_stream(
                stream, subdir="exports", suffix=".zip", max_bytes=settings.max_export_bytes,
                owner_id=export.id,
            )

    # Fence after the slow file copy. If cancellation won, this unique ZIP
    # was never published. A crashed worker or failed unlink is covered by GC.
    try:
        _fence(session, job)
    except JobInterrupted:
        try:
            storage.delete(stored.key)
        except OSError:
            logger.warning("deferred cleanup of interrupted export %s", stored.key, exc_info=True)
        raise
    export.storage_key = stored.key
    export.size_bytes = stored.size_bytes
    export.item_count = len(items)
    export.status = ExportStatus.ready
    export.finished_at = _now()
    # execute_job commits the archive and the successful job together.


def _final_frames(video: Video, start: float, end: float) -> tuple[int, int] | None:
    """``(first, last)`` frame indices (both inclusive) of a final interval, or None.

    Only for frame-accurate videos.  Uses the same rule as the review UI, so frame
    numbers in the export are the ones the reviewer saw; an interval holding no whole
    frame still exports its nearest frame rather than an empty clip.
    """
    if not video.fps or video.frame_count is None:
        return None
    first, end_exclusive = frame_span(start, end, video.fps, video.frame_count)
    first = min(first, video.frame_count - 1)
    return first, max(end_exclusive, first + 1) - 1


def _cut_export_clip(
    item: dict[str, Any],
    archive: zipfile.ZipFile,
    tmp_path: Path,
    storage: LocalStorage,
    extractor: ClipExtractor,
    source_keys: dict[int, str],
    *,
    probe: MediaProbe,
) -> None:
    """Cut one item's clip at its final interval and add it to the archive.

    A media or storage failure leaves ``clip`` as ``{file: None, status: "failed"}``
    and the export carries on: the label is still valid without its clip. The
    temp cut is always removed, so a failed or interrupted cut leaves nothing behind.
    """
    clip = item["clip"]
    name = f"clips/candidate_{item['candidate_id']:05d}.mp4"
    cut = tmp_path / f"cut_{item['candidate_id']}.mp4"
    try:
        if clip["end_seconds"] <= clip["start_seconds"]:
            raise MediaError("CLIP_EXTRACTION_FAILED", "empty final interval")
        source_key = source_keys[item["candidate_id"]]
        if not storage.exists(source_key):
            raise MediaError("CLIP_EXTRACTION_FAILED", "source video file is missing")
        final, fps = item["final"], item["video"]["fps"]
        source = storage.path_for(source_key)
        frame_count = item["video"].get("frame_count")
        if final["start_frame"] is not None and fps:
            if frame_count is not None and frame_at(final["start_seconds"], fps) >= frame_count:
                raise MediaError("CLIP_EXTRACTION_FAILED", "label lies outside the video")
            # Frame-accurate video: pick the frames by number, not by a seek time.
            extractor.extract_frames(source, cut, final["start_frame"], final["end_frame"], fps)
        else:
            extractor.extract(source, cut, clip["start_seconds"], clip["end_seconds"])
        # Verify the *decoded* content, not metadata: a truncated MP4 keeps its
        # header (codec, size, duration), and a 4 ms single frame rounds to a
        # 0.00 s duration, so neither a metadata probe nor a packet count can tell
        # a complete clip from a broken one.  The source-end check still uses the
        # *label* interval, so a truncated source cannot pass merely because its
        # frame count shortened the extracted range.
        expected_frames = None
        if final["start_frame"] is not None and fps:
            # Frame numbers are the selected picture frames.  The label's end can lie
            # in slightly longer sound, so deriving the count from seconds would
            # expect a frame the file does not have.  The source-end and outside-video
            # checks still reject labels that run past the available data.
            expected_frames = max(1, final["end_frame"] - final["start_frame"] + 1)
        probe.verify_clip(
            cut,
            source=source,
            expected_frames=expected_frames,
            start_seconds=final["start_seconds"],
            end_seconds=final["end_seconds"],
        )
        # H.264 does not compress further; skip the deflate pass.
        archive.write(cut, arcname=name, compress_type=zipfile.ZIP_STORED)
        clip["file"], clip["status"] = name, "ready"
    except (MediaError, StorageError) as exc:
        logger.warning("export clip failed for candidate %s: %s", item["candidate_id"], exc)
    finally:
        cut.unlink(missing_ok=True)


def _csv_safe(value: Any) -> Any:
    """Prefix spreadsheet-formula triggers (=, +, -, @) with an apostrophe.

    Checks the first visible character: Excel/Sheets strip leading whitespace
    and control characters, so a tab-prefixed formula would otherwise bypass
    the guard (OWASP CSV injection guidance). Non-strings pass through.
    """
    # Check the first VISIBLE character: spreadsheet apps strip leading
    # whitespace/control characters, so "\t=cmd..." would still execute
    # (review feedback: Emma).
    if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _clean_label(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _action_label(
    action: dict[str, Any] | None, search: dict[str, Any] | None
) -> tuple[str, str]:
    """Return ``(label, source)`` for one exported item.

    Priority is the same everywhere: legacy action name, then a dataset
    search's short name, then its prompt.  Whitespace is collapsed but casing
    is preserved (users see their own spelling).  The source is recorded so a
    consumer can tell whether a short name was supplied or the prompt was the
    only label available.  Calling this once and reusing ``action_name``
    prevents exporters from disagreeing when both short name and prompt exist.
    """
    action_name = _clean_label((action or {}).get("name"))
    if action_name:
        return action_name, "action"
    short_name = _clean_label((search or {}).get("title"))
    prompt = _clean_label((action or {}).get("description")) or _clean_label(
        (search or {}).get("prompt")
    )
    if short_name:
        # If a caller persisted the prompt as the title (an auto-title or a
        # copied refined prompt), prefer the prompt spelling rather than
        # duplicating it under a second, slightly different action label.
        if prompt and short_name.casefold() == prompt.casefold():
            return prompt, "prompt"
        return short_name, "short_name"
    if prompt:
        return prompt, "prompt"
    return "", "none"


def _action_prompt(
    action: dict[str, Any] | None, search: dict[str, Any] | None
) -> str:
    """The action instruction sent to the detector (never a human name)."""
    return _clean_label((action or {}).get("description")) or _clean_label(
        (search or {}).get("prompt")
    )


def _label_polarity(verdict: Any) -> str:
    """Training polarity of a reviewed item; rejected clips are negative examples."""
    if verdict == "true_positive":
        return "positive"
    if verdict == "false_positive":
        return "negative"
    return "unreviewed"


def _labels_csv(items: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "candidate_id",
            "verdict",
            "video_id",
            "video_filename",
            "action_name",
            "start_seconds",
            "end_seconds",
            "proposal_start_seconds",
            "proposal_end_seconds",
            "score",
            "clip_file",
            "reviewed_at",
            "note",
            "label_polarity",
            "prompt",
            "start_frame",
            "end_frame",
        ]
    )
    for item in items:
        action, search = item["action"] or {}, item.get("search") or {}
        label, _source = _action_label(action, search)
        # Manifest items already carry the canonical label from export time.
        # Direct unit callers may omit it; fall back to the same helper.
        label = item.get("action_name") or label
        writer.writerow(
            [
                item["candidate_id"],
                item["verdict"],
                item["video"]["id"],
                _csv_safe(item["video"]["original_filename"]),
                _csv_safe(label),
                item["final"]["start_seconds"],
                item["final"]["end_seconds"],
                item["proposal"]["start_seconds"],
                item["proposal"]["end_seconds"],
                item["proposal"]["score"],
                _csv_safe(item["clip"]["file"] or ""),
                item["reviewed_at"] or "",
                _csv_safe(item["note"] or ""),
                item.get("label_polarity") or _label_polarity(item["verdict"]),
                _csv_safe(_action_prompt(action, search)),
                "" if item["final"]["start_frame"] is None else item["final"]["start_frame"],
                "" if item["final"]["end_frame"] is None else item["final"]["end_frame"],
            ]
        )
    return buffer.getvalue()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _openlabel_document(
    project: Project | Dataset, items: list[dict[str, Any]], exported_at: str
) -> dict[str, Any]:
    """OpenLABEL 1.0.0 view of the export items: one action per candidate, one stream per video."""
    streams: dict[str, Any] = {}
    actions: dict[str, Any] = {}
    for item in items:
        video, action, final = item["video"], item["action"], item["final"]
        search = item.get("search") or {}
        label, _source = _action_label(action, search)
        label = item.get("action_name") or label
        prompt = _action_prompt(action, search)
        stream_key = f"video_{video['id']}"
        if stream_key not in streams:
            props: dict[str, Any] = {"video_id": video["id"]}
            if video["duration_seconds"] is not None:
                props["duration_s"] = video["duration_seconds"]
            if video.get("fps") is not None:
                props["fps"] = video["fps"]
            if video.get("frame_count") is not None:
                props["frame_count"] = video["frame_count"]
            props["checksum_sha256"] = video["checksum_sha256"]
            streams[stream_key] = {
                "type": "camera",
                "uri": video["original_filename"],
                "stream_properties": props,
            }

        prov = item["provenance"]
        num = []
        if action:
            num.append({"name": "action_id", "val": action["id"]})
        num += [
            {"name": "t_start_s", "val": final["start_seconds"]},
            {"name": "t_end_s", "val": final["end_seconds"]},
            {"name": "original_t_start_s", "val": item["proposal"]["start_seconds"]},
            {"name": "original_t_end_s", "val": item["proposal"]["end_seconds"]},
            {"name": "score", "val": item["proposal"]["score"]},
            {
                "name": "annotation_count",
                "val": int(item.get("annotation_count", 0)),
            },
        ]
        text = [
            {"name": "stream", "val": stream_key},
            {"name": "prompt", "val": prompt},
            {"name": "review_status", "val": item["verdict"]},
            {
                "name": "label_polarity",
                "val": item.get("label_polarity") or _label_polarity(item["verdict"]),
            },
        ]
        if item["reviewed_at"]:  # only reviewed candidates carry an annotation
            # Annotator identity is deliberately absent from every export
            # (PO decision, REVIEW_API_CONTRACT §7); only the audit timestamp is
            # exported.
            text.append({"name": "reviewed_at", "val": item["reviewed_at"]})
        if item["clip"]["file"]:
            text.append({"name": "clip_file", "val": item["clip"]["file"]})
        text += [
            {"name": "model", "val": prov["adapter"]},
            {"name": "model_version", "val": prov["adapter_version"]},
        ]
        boolean = [
            {"name": "corrected", "val": item["corrected"] is not None},
            {"name": "proposal_clamped", "val": prov["proposal_clamped"]},
            # No detector score is calibrated yet, so the score is a ranking value only.
            {"name": "score_calibrated", "val": False},
            {"name": "mock", "val": prov["mock"]},
        ]
        candidate_id = item["candidate_id"]
        entry: dict[str, Any] = {
            "name": f"{_slug(label) or 'action'}_{candidate_id}",
            "type": label,
        }
        if final.get("start_frame") is not None:
            # OpenLABEL frame intervals are closed: both limit frames are included.
            entry["frame_intervals"] = [
                {"frame_start": final["start_frame"], "frame_end": final["end_frame"]}
            ]
        entry["action_data"] = {"num": num, "text": text, "boolean": boolean}
        actions[str(candidate_id)] = entry

    return {
        "openlabel": {
            "metadata": {
                "schema_version": "1.0.0",
                "name": f"VLM Annotate export: {project.name}",
                "project": project.name,
                "exported_at": exported_at,
                "time_unit": "seconds",
                "interval_convention": "source-video-relative, half-open [start, end)",
            },
            "streams": streams,
            "actions": actions,
        }
    }


def _activitynet_document(
    project: Project | Dataset, items: list[dict[str, Any]], exported_at: str
) -> dict[str, Any]:
    """ActivityNet-localization-style JSON (``activitynet.json``).

    One ``database`` entry per video; one annotation per exported candidate with
    the canonical ``label``, final ``segment`` ``[start, end]`` in source-video
    seconds and ``label_polarity`` (rejected items are negative examples).
    Reviewer identity is deliberately absent, exactly as in the primary formats.
    """
    database: dict[str, Any] = {}
    labels: set[str] = set()
    for item in items:
        video, action, final = item["video"], item["action"] or {}, item["final"]
        search = item.get("search") or {}
        label, _source = _action_label(action, search)
        label = item.get("action_name") or label
        if label:
            labels.add(label)
        prompt = _action_prompt(action, search)
        key = f"video_{video['id']}"
        entry = database.setdefault(
            key,
            {
                "video_id": video["id"],
                "video_name": video["original_filename"],
                "duration": video.get("duration_seconds"),
                "fps": video.get("fps"),
                "frame_count": video.get("frame_count"),
                "checksum_sha256": video.get("checksum_sha256"),
                "subset": "unassigned",
                "annotations": [],
            },
        )
        annotation: dict[str, Any] = {
            "label": label,
            "action_name": label,
            "segment": [final["start_seconds"], final["end_seconds"]],
            "score": item["proposal"]["score"],
            "label_polarity": item.get("label_polarity")
            or _label_polarity(item["verdict"]),
            "candidate_id": item["candidate_id"],
            "annotation_count": int(item.get("annotation_count", 0)),
            "prompt": prompt,
            "video_id": video["id"],
            "video_name": video["original_filename"],
            "clip": item["clip"]["file"],
            "mock": item["provenance"]["mock"],
            "reviewed_at": item.get("reviewed_at"),
            "start_frame": final.get("start_frame"),
            "end_frame": final.get("end_frame"),
        }
        entry["annotations"].append(annotation)
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "style": "activitynet-localization-1.3",
        "exported_at": exported_at,
        "scope": (
            {"dataset": {"id": project.id, "name": project.name}}
            if isinstance(project, Dataset)
            else {"project": {"id": project.id, "name": project.name}}
        ),
        "units": "seconds, source-video-relative, half-open [start, end)",
        "label_polarity_policy": (
            "true_positive=positive; false_positive=negative; unreviewed=unreviewed"
        ),
        "taxonomy": sorted(labels),
        "database": database,
    }


def _thumos_csv(items: list[dict[str, Any]]) -> str:
    """THUMOS-style flat detection CSV (``thumos.csv``) with negative examples.

    Columns keep the standard ``video_id,label,start,end,score`` shape plus the
    canonical action label, prompt, clip reference and ``label_polarity``.
    Formula-triggering filenames/notes are neutralised; reviewer identity is
    never present.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "video_id",
            "video_filename",
            "label",
            "action_name",
            "start",
            "end",
            "score",
            "label_polarity",
            "candidate_id",
            "annotation_count",
            "prompt",
            "clip_file",
            "mock",
            "reviewed_at",
            "start_frame",
            "end_frame",
        ]
    )
    for item in items:
        video, action, final = item["video"], item["action"] or {}, item["final"]
        search = item.get("search") or {}
        label, _source = _action_label(action, search)
        label = item.get("action_name") or label
        prompt = _action_prompt(action, search)
        writer.writerow(
            [
                video["id"],
                _csv_safe(video["original_filename"]),
                _csv_safe(label),
                _csv_safe(label),
                final["start_seconds"],
                final["end_seconds"],
                item["proposal"]["score"],
                item.get("label_polarity") or _label_polarity(item["verdict"]),
                item["candidate_id"],
                int(item.get("annotation_count", 0)),
                _csv_safe(prompt),
                _csv_safe(item["clip"]["file"] or ""),
                bool(item["provenance"]["mock"]),
                item.get("reviewed_at") or "",
                "" if final.get("start_frame") is None else final["start_frame"],
                "" if final.get("end_frame") is None else final["end_frame"],
            ]
        )
    return buffer.getvalue()


def _export_readme(
    project: Project | Dataset, items: list[dict[str, Any]], include_rejected: bool = False
) -> str:
    mock_items = sum(1 for item in items if item["provenance"]["mock"])
    return (
        f"VLM Annotate dataset export — {type(project).__name__.lower()} #{project.id} {project.name}\n"
        f"schema_version={EXPORT_SCHEMA_VERSION}\n\n"
        "UNITS: all times are seconds relative to the SOURCE video, half-open [start, end).\n"
        "final.start_seconds/final.end_seconds use the human correction when present,\n"
        "otherwise the model proposal; clips are cut at that interval. proposal/preview/corrected\n"
        "are preserved separately (preview = review-time window, not exported).\n\n"
        "manifest.json  full provenance per item\n"
        "labels.csv     flat label table for training/evaluation scripts\n"
        "openlabel.json the same labels as OpenLABEL 1.0.0 (one action per item)\n"
        "activitynet.json (only with format=activitynet) ActivityNet-style localization JSON\n"
        "thumos.csv     (only with format=thumos) THUMOS-style flat detection CSV\n"
        "clips/         one H.264/AAC clip per item, cut at its final interval\n\n"
        "FRAMES: for frame-accurate videos (manifest video.frame_count is set) final.start_frame\n"
        "and final.end_frame are 0-based and both INCLUSIVE; the clip holds exactly those frames.\n"
        "They are empty/null for other videos.\n\n"
        "action_name is the single canonical action label in every file (manifest.json item\n"
        "action_name, labels.csv action_name, openlabel.json actions.<id>.type).  The prompt\n"
        "is kept separately as the detector instruction; reviewer identity is never exported.\n\n"
        "annotation_count is the number of independent reviewer decisions on this candidate.\n"
        "Verdict, note and bounds come from the latest reviewed_at (updated_at), ties on the\n"
        "highest annotation id.  Counts only; reviewer ids and names are never exported.\n\n"
        "POLARITY: label_polarity is positive for true_positive, negative for false_positive and\n"
        "unreviewed otherwise; unreviewed rows are explicit unlabelled snapshots.\n"
        + (
            "Rejected candidates are INCLUDED (include_rejected=true) with their clips, as negative\n"
            "examples.\n\n"
            if include_rejected
            else "Rejected candidates are LEFT OUT (include_rejected=false): ask for them to get\n"
            "negative examples.\n\n"
        )
        + f"Items: {len(items)}; items produced by the MOCK adapter: {mock_items}.\n"
        "MOCK items: random synthetic intervals for UI/workflow testing — not real AI detection.\n"
        "Mock items are NOT model predictions and must be labelled as such in any report.\n"
    )


def _finish(
    session: Session, job: ProcessingJob, status: JobStatus, *, commit: bool = True
) -> None:
    _fence(session, job)
    job.status = status
    job.progress = 1.0
    job.finished_at = _now()
    job.updated_at = _now()
    if status == JobStatus.succeeded and job.kind == JobKind.candidate_proposal:
        job.error_code = job.error_code or None
    if commit:
        session.commit()


# --------------------------------------------------------------------------- #
# SearchVideo status synchronization and Search aggregation
# --------------------------------------------------------------------------- #


def _search_video_for_job(session: Session, job: ProcessingJob) -> SearchVideo | None:
    return session.scalar(select(SearchVideo).where(SearchVideo.job_id == job.id))


def _recompute_search_status(session: Session, search_id: int) -> Search | None:
    """Derive a Search's aggregated status from its SearchVideo rows.

    Rules (per the S3-06 plan):
    * queued  — every SearchVideo is queued
    * running — any SearchVideo is running, OR a mix of queued and done/failed
    * done    — every SearchVideo is done, or no rows remain -> finished_at set
    * failed  — every SearchVideo is failed        -> finished_at set
    * partial — none queued/running, >=1 done, >=1 failed -> finished_at set

    A Search with no SearchVideo rows has nothing left to wait for, so it is
    settled as ``done`` (this is the "every video of the search was deleted"
    case, which must not leave the search stuck in queued/running).

    This derives from whatever the session currently sees.  Callers that share
    a run with other workers must go through :func:`_settle_search_status`,
    which re-derives after committing so a concurrent completion cannot be
    missed.
    """
    # A retry may have replaced job links via a conditional bulk UPDATE.
    # Read the flushed state, even if the session still holds the old objects.
    search = session.get(Search, search_id, populate_existing=True)
    if search is None:
        return None
    rows = list(
        session.scalars(
            select(SearchVideo)
            .where(SearchVideo.search_id == search_id)
            .execution_options(populate_existing=True)
        )
    )
    if not rows:
        search.status = SearchStatus.done
        search.finished_at = search.finished_at or _now()
        search.error_message = None
        return search
    statuses = {row.status for row in rows}

    all_queued = all(row.status == SearchVideoStatus.queued for row in rows)
    any_running = SearchVideoStatus.running in statuses
    all_done = all(row.status == SearchVideoStatus.done for row in rows)
    all_failed = all(row.status == SearchVideoStatus.failed for row in rows)
    none_pending = (
        SearchVideoStatus.queued not in statuses
        and SearchVideoStatus.running not in statuses
    )
    has_done = SearchVideoStatus.done in statuses
    has_failed = SearchVideoStatus.failed in statuses

    if all_done:
        search.status, finished = SearchStatus.done, True
    elif all_failed:
        search.status, finished = SearchStatus.failed, True
    elif none_pending and has_done and has_failed:
        search.status, finished = SearchStatus.partial, True
    elif any_running:
        search.status, finished = SearchStatus.running, False
    elif all_queued:
        search.status, finished = SearchStatus.queued, False
    else:
        # mix of queued and done/failed with no running row
        search.status, finished = SearchStatus.running, False
    # Only stamp finished_at on the way into a terminal state; re-deriving an
    # already-finished search must not keep bumping the timestamp.
    if finished:
        search.finished_at = search.finished_at or _now()
    else:
        search.finished_at = None
    if search.status == SearchStatus.failed:
        search.error_message = next(
            (
                row.error_message
                for row in rows
                if row.status == SearchVideoStatus.failed and row.error_message
            ),
            None,
        )
    else:
        search.error_message = None
    return search


def _lock_search(session: Session, search_id: int) -> None:
    """Take the Search row before deriving it, the lock ``extend_search`` takes too.

    Deriving reads the SearchVideo rows and writes the parent in one transaction.
    Without the lock, an extension can commit new queued videos between that read
    and the write, and the write would then publish a terminal status computed
    before them. PostgreSQL locks the parent row; SQLite ignores ``FOR UPDATE``,
    so the writer is reserved there instead.
    """
    reserve_sqlite_writer(session)
    session.execute(
        select(Search.id).where(Search.id == search_id).with_for_update()
    )


def _settle_search_status(
    session: Session, search_id: int, *, max_rounds: int = 3, commit: bool = True
) -> Search | None:
    """Persist the pending row change, then derive the Search status atomically.

    Two workers can finish the last two videos of the same search at the same
    time.  Each derives the aggregate from what *its own* transaction can see,
    so a worker that read the rows before its peer committed would compute
    ``running`` and could then overwrite the peer's ``done`` — leaving the
    search stuck in ``running`` forever, because nobody derives it again.

    The cure is to commit the SearchVideo row first and only then derive, and to
    keep re-deriving (dropping the stale snapshot with ``expire_all``) until the
    derived status stops changing.  Whoever commits last therefore always reads
    the rows the other worker already committed and settles on the terminal
    state.  See ``test_searches.py::test_concurrent_completion_settles_the_search``.

    ``commit=False`` is for callers that must keep the row change and the
    aggregate inside their *own* transaction (deletion, extension or retry).
    Flush first because autoflush is disabled. The caller owns commit and
    rollback, even when the search has disappeared.

    Each derivation holds the Search lock from the read to the commit
    (:func:`_lock_search`), so an extension that queues new videos is either
    fully visible to it or waits until its result is committed.
    """
    if not commit:
        session.flush()
        _lock_search(session, search_id)
        return _recompute_search_status(session, search_id)
    session.commit()
    previous: SearchStatus | None = None
    search: Search | None = None
    for _ in range(max_rounds):
        session.expire_all()
        # Always release the SQLite writer, including on an early return or
        # exception. The caller's pending writes were committed above.
        with session.begin():
            _lock_search(session, search_id)
            search = _recompute_search_status(session, search_id)
            if search is None:
                return None
            derived = search.status
        if derived == previous:
            break
        previous = derived
    return search


def refresh_searches_for_video(
    session: Session, video_id: int, *, commit: bool = True
) -> list[int]:
    """Detach a video from its searches and re-derive each affected Search.

    Call this *before* deleting the Video row: it owns the SearchVideo rows that
    reference the video (the DB cascade would otherwise remove them silently and
    leave the parent Search stuck).  Returns the affected search ids.

    ``commit=False`` keeps the row removals and the derived statuses in the
    caller's transaction, so ``DELETE /videos/{id}`` can drop the video, its
    searches' rows and the settle in one commit — a crash in between must not
    leave the video alive while its search already claims to be finished.
    """
    rows = list(
        session.scalars(select(SearchVideo).where(SearchVideo.video_id == video_id))
    )
    search_ids = sorted({row.search_id for row in rows})
    for row in rows:
        session.delete(row)
    session.flush()
    for search_id in search_ids:
        # Commit the row removals, then derive — a worker may be finishing
        # another video of the same search right now.  With commit=False the
        # caller owns both steps and the aggregate is derived in place.
        _settle_search_status(session, search_id, commit=commit)
    return search_ids


def settle_searches(session: Session, search_ids: Iterable[int], *, commit: bool = True) -> None:
    """Derive each Search in place (commit=False) or converge after committing.

    Split out for callers that had to keep their own write atomic first — notably
    ``DELETE /videos/{id}``, which drops the video and its SearchVideo rows in one
    transaction and can only converge the aggregate afterwards.
    """
    for search_id in sorted(set(search_ids)):
        _settle_search_status(session, search_id, commit=commit)


def _repair_drifted_search_video(
    session: Session,
    *,
    row_id: int,
    row_status: SearchVideoStatus,
    job_id: int,
    job_status: JobStatus,
    wanted: SearchVideoStatus,
    message: str | None,
) -> bool:
    """Repaint one SearchVideo from its job, but only if both still look as read.

    The sweep reads a page of rows and writes them later, in one transaction, so a
    worker can finish one of those videos in between.  Applying the observation
    taken before the pause would put a ``done`` row — and, through the aggregate,
    a ``done`` Search — back to ``running``.  Re-asserting both observations
    inside the UPDATE closes that window: either the row is still the one we read
    and its job still holds the status that justified the repair, or the write
    does nothing and the next tick observes the newer state.

    Returns ``True`` when the repair was applied.
    """
    current_job_status = (
        select(ProcessingJob.status)
        .where(ProcessingJob.id == job_id)
        .scalar_subquery()
    )
    applied = session.execute(
        update(SearchVideo)
        .where(
            SearchVideo.id == row_id,
            SearchVideo.status == row_status,
            SearchVideo.job_id == job_id,
            current_job_status == job_status,
        )
        .values(status=wanted, error_message=message)
        .execution_options(synchronize_session=False)
    )
    return applied.rowcount == 1


def reconcile_search_state(session: Session, storage: LocalStorage | None = None) -> int:
    """Repair SearchVideo / Search rows that a crash left out of step with their job.

    Every write path now commits the job and its SearchVideo mirror together, so a
    mismatch should not arise going forward; this sweep exists for the rows written
    by older code and for anything a hard kill can still tear apart.  It is
    idempotent and cheap when there is nothing to repair, so the worker calls it on
    every tick alongside :func:`reap_stale_jobs`.

    Five classes of drift are repaired:

    * a SearchVideo whose job already finished (``succeeded``/``failed``/
      ``canceled``) or was requeued, but whose row still says something else — the
      row is repainted from the job, which is the source of truth;
    * a job that is still ``queued``/``running`` while its row claims a terminal
      state — the row is put back to ``queued``/``running``;
    * a Search left in ``queued``/``running`` although all of its videos already
      settled — the aggregate is re-derived;
    * a terminal Search (``done``/``failed``/``partial``) that still has a ``queued``/
      ``running`` video — the aggregate is re-derived, because a terminal parent
      contradicts a child that is in flight;
    * candidates still owned by a job that a search retry replaced, see
      :func:`supersede_candidates`.

    The repaint is a conditional UPDATE that re-asserts the job status and the row
    status observed before the sweep wrote, so a video that finished or was
    requeued while the sweep was paused is left for the next tick instead of being
    dragged back to the state this sweep read.  One residual window is accepted: an
    ABA on the job (``queued -> running -> queued`` by the reaper between read and
    write) can let the old observation through.  That is self-healing — the next
    tick sees the disagreement and repaints — and it can never lose a newer
    *finished* result, which is the failure this guard exists to prevent.

    Returns the number of rows changed — the SearchVideo rows repainted or cleaned
    up plus the Search rows whose aggregate actually moved — so 0 means the sweep found
    nothing to do.  A sweep that only settles a stale aggregate must not report
    0, or a caller would take a torn database for a clean one.
    """
    repaired = _repair_superseded_candidates(session, storage)
    settled_searches: set[int] = set()

    expected = {
        JobStatus.succeeded: SearchVideoStatus.done,
        JobStatus.failed: SearchVideoStatus.failed,
        JobStatus.canceled: SearchVideoStatus.failed,
        JobStatus.running: SearchVideoStatus.running,
        JobStatus.queued: SearchVideoStatus.queued,
    }
    # Select only rows that already disagree, so an idle tick stays cheap.
    drift = or_(
        *[
            and_(ProcessingJob.status == job_status, SearchVideo.status != row_status)
            for job_status, row_status in expected.items()
        ]
    )
    rows = session.execute(
        select(SearchVideo, ProcessingJob)
        .join(ProcessingJob, SearchVideo.job_id == ProcessingJob.id)
        .where(SearchVideo.job_id.is_not(None), drift)
        .limit(200)
    ).all()
    for search_video, job in rows:
        wanted = expected[job.status]
        message = None
        if wanted == SearchVideoStatus.failed:
            message = job.error_message if job.status == JobStatus.failed else "Job canceled"
        # Capture scalars before writing: the ORM instances stay usable after the
        # bulk UPDATE (``expire_on_commit=False``) and must not be written again
        # from this stale read.
        row_id = search_video.id
        row_status = search_video.status
        job_id = job.id
        job_status = job.status
        search_id = search_video.search_id
        applied = _repair_drifted_search_video(
            session,
            row_id=row_id,
            row_status=row_status,
            job_id=job_id,
            job_status=job_status,
            wanted=wanted,
            message=message,
        )
        if not applied:
            # The job or the row moved on while this sweep was paused: the newer
            # state wins, so leave it alone and let the next tick re-observe.
            continue
        logger.warning(
            "reconciled search video %s: job %s is %s, row was %s",
            row_id,
            job_id,
            job_status.value,
            row_status.value,
        )
        settled_searches.add(search_id)
        repaired += 1

    # A Search is only "in progress" while one of its videos is.  Derive only the
    # searches whose rows have all settled but whose own status has not: deriving
    # genuinely running searches on every tick would churn the row for nothing.
    terminal_rows = session.execute(
        select(SearchVideo.search_id)
        .where(SearchVideo.status.in_((SearchVideoStatus.queued, SearchVideoStatus.running)))
        .distinct()
    ).all()
    still_busy = {row[0] for row in terminal_rows}
    unfinished = session.scalars(
        select(Search.id).where(
            Search.status.in_(
                (SearchStatus.queued, SearchStatus.running, SearchStatus.partial)
            )
        )
    ).all()
    for search_id in unfinished:
        if search_id not in still_busy:
            settled_searches.add(search_id)

    # Older builds committed a retry before reopening its parent. Recover
    # terminal searches left behind by an interruption between those commits.
    if still_busy:
        stale_terminal = session.scalars(
            select(Search.id).where(
                Search.status.in_((SearchStatus.done, SearchStatus.failed, SearchStatus.partial)),
                Search.id.in_(list(still_busy)),
            )
        ).all()
        settled_searches.update(stale_terminal)

    if not settled_searches:
        return repaired
    # Remember what each aggregate said before deriving: only a real change counts
    # as a repair, so a sweep that finds nothing still returns 0.
    before = {
        search.id: search.status
        for search in session.scalars(
            select(Search).where(Search.id.in_(list(settled_searches)))
        )
    }
    session.commit()
    for search_id in sorted(settled_searches):
        settled = _settle_search_status(session, search_id)
        if settled is not None and before.get(search_id) != settled.status:
            repaired += 1
    return repaired


def _repair_superseded_candidates(session: Session, storage: LocalStorage | None) -> int:
    """Clean up the duplicates left by search retries of older builds (issue #151).

    Only settled videos: a queued or running job replaces its own rows. Starting
    from the jobs no SearchVideo points at keeps an idle tick cheap.
    """
    owners = select(SearchVideo.job_id).where(SearchVideo.job_id.is_not(None))
    replaced = ProcessingJob.id.not_in(owners)
    # The row can lag behind its job, so the job must have finished too.
    active = select(ProcessingJob.id).where(
        ProcessingJob.status.in_((JobStatus.queued, JobStatus.running))
    )
    settled = and_(
        SearchVideo.status.in_((SearchVideoStatus.done, SearchVideoStatus.failed)),
        SearchVideo.job_id.not_in(active),
    )
    found = session.execute(
        select(SearchVideo.id, SearchVideo.job_id)
        .select_from(ProcessingJob)
        .join(Candidate, Candidate.job_id == ProcessingJob.id)
        .join(
            SearchVideo,
            and_(
                SearchVideo.search_id == Candidate.search_id,
                SearchVideo.video_id == Candidate.video_id,
            ),
        )
        .where(replaced, SearchVideo.job_id.is_not(None), settled)
        .distinct()
        .limit(200)
    ).all()
    session.commit()
    repaired = 0
    for row_id, job_id in found:
        reserve_sqlite_writer(session)
        # A retry may have replaced the job again since the read above.
        row = session.scalar(
            select(SearchVideo)
            .where(SearchVideo.id == row_id, SearchVideo.job_id == job_id, settled)
            .with_for_update()
        )
        if row is not None:
            try:
                if storage is None:
                    storage = LocalStorage(get_settings().storage_root)
                count = supersede_candidates(
                    session,
                    search_id=row.search_id,
                    video_id=row.video_id,
                    job_id=job_id,
                    repair_storage=storage,
                )
            except OSError:
                session.rollback()
                logger.warning(
                    "Cannot check previews for search video %s, deferring repair",
                    row_id,
                    exc_info=True,
                )
                continue
            logger.warning(
                "search %s, video %s: cleaned up %d candidate(s) of superseded jobs",
                row.search_id, row.video_id, count,
            )
            repaired += count > 0
        session.commit()
    return repaired


def _commit_with_search_video(session: Session, job: ProcessingJob) -> None:
    """Commit the job's new state together with its SearchVideo mirror, then settle.

    The failure paths must not commit the job alone: a crash in between would
    leave a failed job whose SearchVideo still says "running", and nothing would
    ever recompute that search again. A retry also reopens the parent in that
    transaction so clients can see the queued work as soon as it is committed.
    """
    job_id = job.id
    failed = job.status == JobStatus.failed
    if failed:
        _fail_pending_previews(session, job)
    sv = _search_video_for_job(session, job)
    search_id = None
    if sv is not None:
        sv.status = SearchVideoStatus.failed if failed else SearchVideoStatus.queued
        sv.error_message = job.error_message if failed else None
        search_id = sv.search_id
        if job.status == JobStatus.queued:
            # A direct job retry can reopen a terminal search. Publish both
            # state changes together, just like a search-level retry.
            _settle_search_status(session, search_id, commit=False)
    session.commit()
    if search_id is not None:
        _settle_search_status(session, search_id)
    logger.debug("job %s mirrored onto search video %s", job_id, search_id)


def _record_failure(
    session: Session,
    job: ProcessingJob,
    code: str,
    exc: Exception,
    *,
    settings: Settings,
    retryable: bool,
    message: str | None = None,
    diagnostics: dict[str, Any] | None = None,
    commit: bool = True,
) -> None:
    _fence(session, job)
    job.error_code = code
    detail = (message or str(exc))[:4000]
    job.error_message = detail
    job.updated_at = _now()
    job.stages_json = _interrupted_stages(job)
    if diagnostics is not None:
        job.diagnostics_json = json.dumps(diagnostics, sort_keys=True, separators=(",", ":"))
        logger.info(
            "candidate_proposal_diagnostics job_id=%s adapter=%s status=failed "
            "provider_raw_count=%d adapter_validated_count=%d worker_ranked_count=%d "
            "adapter_batches=%s succeeded_batches=%s provider_requests=%s "
            "rate_limit_retries=%s token_usage=%s",
            job.id,
            diagnostics.get("adapter_name"),
            diagnostics.get("provider_raw_count", 0),
            diagnostics.get("adapter_validated_count", 0),
            diagnostics.get("worker_ranked_count", 0),
            diagnostics.get("adapter_batches"),
            diagnostics.get("succeeded_batches"),
            diagnostics.get("provider_requests"),
            diagnostics.get("rate_limit_retries"),
            diagnostics.get("token_usage"),
            extra={"candidate_diagnostics": diagnostics},
        )
    if retryable and job.attempts < job.max_attempts:
        delay = settings.worker_retry_backoff_seconds * max(1, job.attempts)
        job.status = JobStatus.queued
        job.progress = 0.0
        job.available_at = _now() + timedelta(seconds=delay)
        logger.info("job %s requeued after %s: %s", job.id, code, exc)
    else:
        job.status = JobStatus.failed
        job.finished_at = _now()
        if job.kind == JobKind.dataset_export:
            _fail_export(session, job.export_id, detail)
    if commit:
        session.commit()


def fail_job_now(session: Session, job: ProcessingJob, code: str, message: str) -> ProcessingJob:
    """Non-retryable failure decided before execution starts (e.g. adapter missing).

    Fences first, like ``execute_job``: this runs *before* the job's first write,
    so a job canceled (or reclaimed) between the claim and this point must keep
    the state its canceller gave it.  Without the fence the preflight failure
    happily overwrote ``canceled`` with ``failed`` and mirrored that onto the
    SearchVideo, resurrecting a cancellation that had already settled the search
    as ``failed`` with reason "Job canceled".
    """
    job_id = inspect(job).identity[0]
    try:
        _fence(session, job)
    except JobInterrupted:
        session.rollback()
        logger.info("job %s no longer owned by this worker; not failing it", job_id)
        return job
    job.status = JobStatus.failed
    job.error_code = code
    job.error_message = message[:4000]
    if job.kind == JobKind.candidate_proposal:
        job.diagnostics_json = "{}"
    job.finished_at = _now()
    job.updated_at = _now()
    if job.kind == JobKind.dataset_export:
        _fail_export(session, job.export_id, message)
    # Job row and SearchVideo mirror commit together, then the search is settled.
    _commit_with_search_video(session, job)
    return job


def retry_job(session: Session, job: ProcessingJob) -> ProcessingJob:
    # A search job (``action_id`` is NULL: it was enqueued by a search, not by an
    # action) is only runnable while its SearchVideo still points at it.  Once a
    # search retry has linked a replacement job, or the video/SearchVideo row is
    # gone, re-queueing this one could only ever produce a guaranteed failure --
    # ``_run_candidate_job`` would raise "search no longer exists for this job".
    if job.kind == JobKind.candidate_proposal and job.action_id is None:
        # A concurrent search retry can replace this link. Lock it until the
        # queued state is visible, then a competing conditional swap will fail.
        reserve_sqlite_writer(session)
        linked = session.scalar(
            select(SearchVideo.id).where(SearchVideo.job_id == job.id).with_for_update()
        )
        if linked is None:
            raise ApiError(
                409,
                "JOB_SUPERSEDED",
                "this job was replaced by a newer run of its search",
            )
        session.refresh(job)
    if job.status not in (JobStatus.failed, JobStatus.canceled):
        raise ApiError(
            409,
            "JOB_NOT_RETRYABLE",
            "only failed or canceled jobs can be retried",
        )
    job.status = JobStatus.queued
    job.attempts = 0
    job.progress = 0.0
    job.stages_json = job_stages.fold_live(job.stages_json)
    job.error_code = None
    job.error_message = None
    job.diagnostics_json = "{}"
    job.finished_at = None
    job.available_at = _now()
    job.updated_at = _now()
    if job.export_id:
        export = session.get(DatasetExport, job.export_id)
        if export is not None:
            export.status = ExportStatus.queued
            export.error_message = None
    # The SearchVideo mirrors the job: back to queued, and the parent Search
    # leaves its terminal state (finished_at is cleared by the recompute).  Both
    # rows move in one transaction so a crash cannot split them.
    _commit_with_search_video(session, job)
    return job


def cancel_job(session: Session, job: ProcessingJob) -> ProcessingJob:
    """Cancel a queued or running job; a running worker notices at its next fence."""
    job_id = job.id
    moment = _now()
    result = session.execute(
        update(ProcessingJob)
        .where(
            ProcessingJob.id == job_id,
            ProcessingJob.status.in_((JobStatus.queued, JobStatus.running)),
        )
        .values(
            status=JobStatus.canceled,
            finished_at=moment,
            updated_at=moment,
            stages_json=job_stages.fold_live(job.stages_json, now=moment),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        session.rollback()
        raise ApiError(409, "JOB_NOT_CANCELABLE", "only queued or running jobs can be canceled")
    # The UPDATE used synchronize_session=False, so the ORM instance still holds
    # the pre-cancel state; mirror the new status in memory before syncing the
    # SearchVideo row in this same transaction.
    job.status = JobStatus.canceled
    job.finished_at = moment
    _fail_pending_previews(session, job)
    sv = _search_video_for_job(session, job)
    search_id = None
    if sv is not None:
        sv.status = SearchVideoStatus.failed
        sv.error_message = "Job canceled"
        search_id = sv.search_id
    if job.export_id:
        session.execute(
            update(DatasetExport)
            .where(
                DatasetExport.id == job.export_id,
                DatasetExport.status.in_((ExportStatus.queued, ExportStatus.running)),
            )
            .values(status=ExportStatus.failed, error_message="canceled")
            .execution_options(synchronize_session=False)
        )
    session.commit()
    if search_id is not None:
        # Derive only now: the SearchVideo row must be visible to peers first.
        _settle_search_status(session, search_id)
    # A dataset deletion can now cascade through this terminal job.
    current = session.get(ProcessingJob, job_id, populate_existing=True)
    if current is None:
        raise ApiError(404, "JOB_NOT_FOUND", f"job {job_id} does not exist")
    return current


__all__ = [
    "cancel_job",
    "claim_next_job",
    "enqueue_candidate_job",
    "enqueue_export_job",
    "execute_job",
    "fail_job_now",
    "heartbeat",
    "reap_stale_jobs",
    "reconcile_search_state",
    "refresh_searches_for_video",
    "retry_job",
    "settle_searches",
    "supersede_candidates",
]
