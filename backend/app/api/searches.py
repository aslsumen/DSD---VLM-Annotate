"""Search fan-out and read endpoints (Sprint 3, S3-06)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy import Row, Select, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..access import lock_dataset
from ..adapters.registry import get_adapter
from ..config import Settings
from ..deps import (
    Principal,
    get_current_principal,
    get_db,
    get_video_or_404,
    require_roles,
    settings_dep,
)
from ..errors import ApiError
from ..models import (
    Annotation,
    Candidate,
    Dataset,
    JobStatus,
    ProcessingJob,
    Search,
    SearchStatus,
    SearchVideo,
    SearchVideoStatus,
    UserRole,
    Verdict,
    Video,
    VideoStatus,
    utcnow,
)
from ..schemas import (
    CandidateOut,
    SearchCreate,
    SearchDetailOut,
    SearchOut,
    SearchVideoOut,
)
from ..services.pipeline import (
    cancel_job,
    enqueue_candidate_job,
    settle_searches,
    supersede_candidates,
)
from ..services.review import (
    candidate_out,
    viewer_clock_versions,
    viewer_join_condition,
    viewer_key,
)
from .datasets import _require_access

logger = logging.getLogger(__name__)

router = APIRouter(tags=["searches"])

#: Fields that define *what a search does*.  Two requests may share an
#: Idempotency-Key only if all of them match; ``title`` is deliberately absent
#: (presentation only) and so is the resolved video set (derived, not requested).
SCOPE_FIELDS: tuple[str, ...] = (
    "dataset_id",
    "prompt",
    "params",
    "adapter_name",
    "video_ids",
)


def _search_or_404(session: Session, search_id: int) -> Search:
    search = session.get(Search, search_id)
    if search is None:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search_id} does not exist")
    return search


def _require_search_access(session: Session, principal: Principal, search: Search) -> None:
    dataset = session.get(Dataset, search.dataset_id)
    if dataset is None:
        raise ApiError(404, "DATASET_NOT_FOUND", "the search's dataset no longer exists")
    _require_access(session, principal, dataset)


def _auto_title(prompt: str) -> str:
    """Short automatic title for long prompts: first 60 chars, trimmed cleanly."""
    trimmed = prompt.strip()
    if len(trimmed) <= 60:
        return trimmed
    head = trimmed[:60].rsplit(" ", 1)[0] if " " in trimmed[:60] else trimmed[:60]
    return head.rstrip(" ,;:") or head


_VIDEO_COLUMNS = (
    SearchVideo,
    ProcessingJob.progress,
    ProcessingJob.started_at,
    ProcessingJob.finished_at,
    ProcessingJob.status.label("job_status"),
)


def _aggregate_many(
    session: Session, search_ids: list[int], principal: Principal
) -> dict[int, dict[str, int | float]]:
    """Per-search video-status, candidate and progress counts, in a constant number of queries."""
    if not search_ids:
        return {}
    rows = session.execute(
        select(*_VIDEO_COLUMNS)
        .outerjoin(ProcessingJob, ProcessingJob.id == SearchVideo.job_id)
        .where(SearchVideo.search_id.in_(search_ids))
    )
    counts = _video_counts(search_ids, rows)
    for search_id, total in session.execute(
        select(Candidate.search_id, func.count())
        .where(Candidate.search_id.in_(search_ids))
        .group_by(Candidate.search_id)
    ):
        counts[search_id]["candidates_total"] = total
    # reviewed_total is the caller's own progress: another annotator's work
    # must not leak into an annotator's view or inflate their counters.
    key = viewer_key(principal)
    owner_filter = (
        Annotation.reviewer_user_id.is_(None)
        if key is None
        else Annotation.reviewer_user_id == key
    )
    for search_id, reviewed in session.execute(
        select(Candidate.search_id, func.count(func.distinct(Candidate.id)))
        .join(Annotation, Annotation.candidate_id == Candidate.id)
        .where(Candidate.search_id.in_(search_ids), owner_filter)
        .group_by(Candidate.search_id)
    ):
        counts[search_id]["reviewed_total"] = reviewed
    return counts


def _with_counts(search: Search, counts: dict[str, int | float]) -> SearchOut:
    out = SearchOut.model_validate(search)
    for key, value in counts.items():
        setattr(out, key, value)
    return out


def _video_counts(
    search_ids: list[int], rows: Iterable[Row],
) -> dict[int, dict[str, int | float]]:
    """Derive progress and timing from the video rows returned by the caller."""
    counts: dict[int, dict[str, int | float]] = {
        search_id: {
            "total_videos": 0,
            "queued_videos": 0,
            "running_videos": 0,
            "done_videos": 0,
            "failed_videos": 0,
            "canceled_videos": 0,
            "candidates_total": 0,
            "reviewed_total": 0,
            "progress": 0.0,
            "started_at": None,
            "elapsed_seconds": 0.0,
        }
        for search_id in search_ids
    }
    field_by_status = {
        SearchVideoStatus.queued: "queued_videos",
        SearchVideoStatus.running: "running_videos",
        SearchVideoStatus.done: "done_videos",
        SearchVideoStatus.failed: "failed_videos",
    }
    progress_sum: dict[int, float] = dict.fromkeys(search_ids, 0.0)
    starts: dict[int, datetime] = {}
    finishes: dict[int, datetime] = {}
    for result in rows:
        row = result.SearchVideo
        job_started, job_finished = result.started_at, result.finished_at
        bucket = counts.get(row.search_id)
        if bucket is None:  # pragma: no cover - guarded by the filter above
            continue
        bucket["total_videos"] += 1
        bucket[field_by_status[row.status]] += 1
        if row.status is SearchVideoStatus.failed and result.job_status == JobStatus.canceled:
            bucket["canceled_videos"] += 1
        if row.status in (SearchVideoStatus.done, SearchVideoStatus.failed):
            progress_sum[row.search_id] += 1.0
        elif row.status is SearchVideoStatus.running:
            progress_sum[row.search_id] += min(max(result.progress or 0.0, 0.0), 1.0)
        if job_started is not None:
            current = starts.get(row.search_id)
            if current is None or job_started < current:
                starts[row.search_id] = job_started
        if job_finished is not None:
            current = finishes.get(row.search_id)
            if current is None or job_finished > current:
                finishes[row.search_id] = job_finished
    for search_id, bucket in counts.items():
        if bucket["total_videos"]:
            bucket["progress"] = progress_sum[search_id] / bucket["total_videos"]
        started = starts.get(search_id)
        bucket["started_at"] = started
        if started is not None:
            terminal = (
                bucket["queued_videos"] == 0 and bucket["running_videos"] == 0
            )
            end = finishes.get(search_id) if terminal else None
            end = end or utcnow()
            bucket["elapsed_seconds"] = round(max(0.0, (end - started).total_seconds()), 1)
    return counts


def _new_videos_stmt(search: Search) -> Select[tuple[Video]]:
    """Ready videos of the search's dataset that the search has not run on yet (DS-7).

    A search over "every ready video" takes every ready video it has no row for:
    one uploaded after the search, or one that was still being probed when it
    started.  A search over an explicit selection only takes videos uploaded
    after it: the videos left out of the selection stay out.
    """
    scope = _load_scope(search.request_scope_json)
    stmt = select(Video).where(
        Video.dataset_id == search.dataset_id,
        Video.status == VideoStatus.ready,
        Video.id.not_in(select(SearchVideo.video_id).where(SearchVideo.search_id == search.id)),
    )
    # Only an explicit null proves that the original request covered all ready videos.
    if not scope or "video_ids" not in scope or scope["video_ids"] is not None:
        stmt = stmt.where(Video.created_at > search.created_at)
    return stmt


def _detail(session: Session, search: Search, principal: Principal) -> SearchDetailOut:
    """Read mutable parent fields, counts and videos in one database snapshot.

    An extension can commit between any two SELECTs, even in a PostgreSQL
    READ COMMITTED transaction. Keep immutable creation metadata on the
    original object and avoid repeating its potentially large request scope.
    """
    new_videos = _new_videos_stmt(search).with_only_columns(func.count(Video.id))
    candidates = select(func.count(Candidate.id)).where(Candidate.search_id == search.id)
    reviewed = (
        select(func.count(func.distinct(Candidate.id)))
        .join(Annotation, viewer_join_condition(principal))
        .where(Candidate.search_id == search.id)
    )
    rows = session.execute(
        select(
            *_VIDEO_COLUMNS,
            Search.status.label("search_status"),
            Search.finished_at.label("search_finished_at"),
            Search.error_message.label("search_error"),
            new_videos.correlate(None).scalar_subquery().label("new_videos"),
            candidates.scalar_subquery().label("candidates_total"),
            reviewed.scalar_subquery().label("reviewed_total"),
        )
        .select_from(Search)
        .outerjoin(SearchVideo, SearchVideo.search_id == Search.id)
        .outerjoin(ProcessingJob, ProcessingJob.id == SearchVideo.job_id)
        .where(Search.id == search.id)
        .order_by(SearchVideo.video_id)
        .execution_options(populate_existing=True)
    ).all()
    if not rows:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search.id} does not exist")
    first = rows[0]
    videos = [row for row in rows if row.SearchVideo is not None]
    counts = _video_counts([search.id], videos)[search.id]
    out = _with_counts(search, counts)
    out.status = first.search_status
    out.finished_at = first.search_finished_at
    out.error_message = first.search_error
    out.candidates_total, out.reviewed_total = first.candidates_total, first.reviewed_total
    return SearchDetailOut(
        **out.model_dump(), new_videos=first.new_videos,
        videos=[SearchVideoOut.model_validate(row.SearchVideo) for row in videos],
    )


def _legacy_initial_video_ids(session: Session, search: Search) -> list[int]:
    """Legacy extensions only add later uploads. Exclude those on creation replay."""
    return sorted(
        session.scalars(
            select(SearchVideo.video_id)
            .join(Video, Video.id == SearchVideo.video_id)
            .where(SearchVideo.search_id == search.id, Video.created_at <= search.created_at)
        )
    )


def _request_scope(
    dataset_id: int,
    prompt: str,
    params: dict[str, object],
    adapter_name: str | None,
    requested_ids: list[int] | None,
) -> dict[str, object]:
    """The fields that define *what a search does*, in canonical form.

    ``video_ids`` is ``None`` when the caller omitted it ("every ready video").
    That is a different request from any explicit subset, so ``None`` must not be
    normalised to a list here -- it only becomes a set on comparison.
    """
    return {
        "dataset_id": dataset_id,
        "prompt": prompt,
        "params": params,
        "adapter_name": adapter_name,
        "video_ids": None if requested_ids is None else sorted(set(requested_ids)),
    }


def _dump_scope(scope: dict[str, object]) -> str:
    """Serialise a scope deterministically, so equal requests store equal text."""
    return json.dumps(scope, sort_keys=True, separators=(",", ":"))


def _load_scope(raw: str | None) -> dict[str, object] | None:
    """Parse a stored scope, or ``None`` when the row predates the column."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):  # pragma: no cover - only a corrupt row
        logger.warning("unreadable request scope stored on a search: %r", raw)
        return None
    if not isinstance(parsed, dict) or not parsed:
        return None
    return parsed


def _mismatched_fields(
    session: Session, existing: Search, wanted: dict[str, object]
) -> list[str]:
    """Names of the scope fields whose stored value differs from ``wanted``.

    An empty list means the stored search answers the same request, so the call
    is a replay.  Historical rows (stored before ``request_scope_json`` existed)
    have no snapshot; for those the old dataset + prompt comparison is used and
    the video scope is checked against the live rows as a best effort.
    """
    stored = _load_scope(existing.request_scope_json)
    if stored is None:
        logger.warning(
            "search %s has no stored request scope; falling back to its current rows",
            existing.id,
        )
        legacy: list[str] = []
        if existing.dataset_id != wanted["dataset_id"]:
            legacy.append("dataset_id")
        if existing.prompt != wanted["prompt"]:
            legacy.append("prompt")
        if legacy:
            return legacy
        requested_ids = wanted["video_ids"]
        if requested_ids is None:
            return []
        if _legacy_initial_video_ids(session, existing) != list(requested_ids):
            legacy.append("video_ids")
        return legacy

    mismatches: list[str] = []
    for field in SCOPE_FIELDS:
        if stored.get(field) != wanted[field]:
            mismatches.append(field)
    return mismatches


def _replay_or_conflict(
    session: Session, existing: Search, wanted: dict[str, object], principal: Principal
) -> SearchDetailOut:
    """Return the original search, or 409 if the key was reused for another request."""
    mismatches = _mismatched_fields(session, existing, wanted)
    if mismatches:
        raise ApiError(
            409,
            "IDEMPOTENCY_KEY_REUSED",
            "this Idempotency-Key was already used with a different request",
            {"mismatched_fields": mismatches},
        )
    return _detail(session, existing, principal)


@router.post(
    "/datasets/{dataset_id}/searches",
    response_model=SearchDetailOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_search(
    dataset_id: int,
    payload: SearchCreate,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", max_length=100
    ),
) -> SearchDetailOut:
    dataset = lock_dataset(session, dataset_id)
    _require_access(session, principal, dataset)

    # None = "every ready video"; a list is compared on replay to detect a
    # different request reusing the same Idempotency-Key.
    requested_ids = (
        list(dict.fromkeys(payload.video_ids)) if payload.video_ids is not None else None
    )

    # A blank header means "no key", otherwise an all-space value would be stored
    # as "" and collide with the next blank one through the unique constraint.
    key = (idempotency_key.strip() or None) if idempotency_key else None

    # What this request asks for, captured before anything is resolved: a replay
    # must be judged on the request itself, not on rows that later change
    # (deleting a selected video used to break its own replay).  ``adapter_name``
    # is stored resolved, so omitting it and naming the same default adapter are
    # the same request.
    scope = _request_scope(
        dataset_id=dataset_id,
        prompt=payload.prompt,
        params=payload.params,
        adapter_name=payload.adapter_name or settings.vlm_adapter,
        requested_ids=requested_ids,
    )

    # Replay: a double click must return the original search, not fan out again.
    # Checked before resolving the adapter and the videos, so a repeat still
    # returns the original search after a video was deleted or an adapter was
    # removed from the configuration.
    if key is not None:
        existing = session.scalar(select(Search).where(Search.idempotency_key == key))
        if existing is not None:
            return _replay_or_conflict(session, existing, scope, principal)

    adapter = get_adapter(payload.adapter_name, settings)

    # Resolve ready videos in the dataset, optionally filtered to the requested list.
    stmt = select(Video).where(
        Video.dataset_id == dataset_id, Video.status == VideoStatus.ready
    )
    if requested_ids is not None:
        videos = list(session.scalars(stmt.where(Video.id.in_(requested_ids))))
        found = {video.id for video in videos}
        missing = [vid for vid in requested_ids if vid not in found]
        if missing:
            raise ApiError(
                422,
                "VIDEOS_NOT_IN_DATASET",
                "some requested videos do not belong to this dataset or are not ready",
                {"missing": missing},
            )
    else:
        videos = list(session.scalars(stmt.order_by(Video.id)))

    search = Search(
        dataset_id=dataset_id,
        prompt=payload.prompt,
        title=(payload.title or _auto_title(payload.prompt)),
        status=SearchStatus.queued,
        created_by_id=principal.user.id if principal.user is not None else None,
        idempotency_key=key,
        request_scope_json=_dump_scope(scope),
    )
    session.add(search)
    try:
        session.flush()
    except IntegrityError:
        # Lost a race against a concurrent request with the same key.
        session.rollback()
        if key is None:  # pragma: no cover - the key column is the only unique field
            raise
        existing = session.scalar(select(Search).where(Search.idempotency_key == key))
        if existing is None:  # pragma: no cover - defensive
            raise
        return _replay_or_conflict(session, existing, scope, principal)

    if not videos:
        search.status = SearchStatus.done
        search.finished_at = utcnow()
    else:
        for video in videos:
            job = enqueue_candidate_job(
                session,
                video=video,
                action=None,
                adapter_name=adapter.name,
                params=payload.params,
                idempotency_key=None,
                max_attempts=settings.worker_max_attempts,
            )
            session.add(
                SearchVideo(
                    search_id=search.id,
                    video_id=video.id,
                    job_id=job.id,
                    status=SearchVideoStatus.queued,
                )
            )
    # An empty search is immediately deletable. Read the response while the
    # dataset lock still covers both the parent and its last pending video.
    session.flush()
    detail = _detail(session, search, principal)
    session.commit()
    return detail


@router.get("/datasets/{dataset_id}/searches", response_model=list[SearchOut])
def list_searches(
    dataset_id: int,
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
    status_filter: SearchStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[SearchOut]:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise ApiError(404, "DATASET_NOT_FOUND", f"dataset {dataset_id} does not exist")
    _require_access(session, principal, dataset)

    stmt = select(Search).where(Search.dataset_id == dataset_id)
    if status_filter is not None:
        stmt = stmt.where(Search.status == status_filter)
    searches = list(
        session.scalars(
            stmt.order_by(Search.created_at.desc(), Search.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    counts = _aggregate_many(session, [search.id for search in searches], principal)
    return [_with_counts(search, counts[search.id]) for search in searches]


@router.get("/searches/{search_id}", response_model=SearchDetailOut)
def get_search(
    search_id: int,
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
) -> SearchDetailOut:
    search = _search_or_404(session, search_id)
    _require_search_access(session, principal, search)
    return _detail(session, search, principal)


@router.post(
    "/datasets/{dataset_id}/searches/{search_id}/cancel",
    response_model=SearchDetailOut,
)
def cancel_search(
    dataset_id: int,
    search_id: int,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> SearchDetailOut:
    """Cancel every queued or running video of a search.

    The meaning is "make sure nothing is running here", so a search that is
    already settled is returned unchanged with 200 instead of failing: the
    frontend retries this on a flaky connection.  A video whose job finishes
    while this request is in flight is already settled too, so the resulting
    ``409 JOB_NOT_CANCELABLE`` from ``cancel_job`` is swallowed.
    """
    search = _search_or_404(session, search_id)
    if search.dataset_id != dataset_id:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search_id} does not exist")
    _require_search_access(session, principal, search)

    job_ids = list(
        session.scalars(
            select(ProcessingJob.id).where(
                ProcessingJob.id.in_(
                    select(SearchVideo.job_id).where(SearchVideo.search_id == search_id)
                ),
                ProcessingJob.status.in_((JobStatus.queued, JobStatus.running)),
            )
        )
    )
    for job_id in job_ids:
        # Each cancellation may expire all remaining jobs in the session.
        job = session.get(ProcessingJob, job_id)
        if job is None:
            continue
        # cancel_job repaints the SearchVideo mirror and settles the aggregate.
        # A worker may finish this job between the query above and the conditional
        # update inside cancel_job; that surfaces as JOB_NOT_CANCELABLE, which is
        # not an error here -- the video is simply already settled.
        try:
            cancel_job(session, job)
        except ApiError as exc:
            if exc.code not in ("JOB_NOT_CANCELABLE", "JOB_NOT_FOUND"):
                raise
            session.rollback()
    # Each cancel_job committed, so the dataset may have been deleted since the
    # last one: answer 404 rather than failing to refresh a vanished row.
    session.expire_all()
    search = _search_or_404(session, search_id)
    return _detail(session, search, principal)


@router.post(
    "/datasets/{dataset_id}/searches/{search_id}/retry",
    response_model=SearchDetailOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_search(
    dataset_id: int,
    search_id: int,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> SearchDetailOut:
    """Re-queue the failed or canceled videos of a search, leaving finished ones alone.

    The restart of each video is a compare-and-swap on the row that was read:
    the ``SearchVideo`` only moves to the replacement job while it still points
    at the failed job this request saw.  Two retries released together therefore
    queue one replacement per video, and the loser of the race answers 202 with
    the restarted search instead of failing -- the caller asked for "make this
    run again", which is true.

    The swap also hands over the candidates of the replaced job: reviewed ones
    move to the replacement, the others are deleted (see ``supersede_candidates``).
    """
    search = _search_or_404(session, search_id)
    if search.dataset_id != dataset_id:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search_id} does not exist")
    _require_search_access(session, principal, search)

    scope = _load_scope(search.request_scope_json) or {}
    fallback_params = scope.get("params") if isinstance(scope.get("params"), dict) else {}
    fallback_adapter = scope.get("adapter_name")

    eligible = False
    rows = list(
        session.scalars(select(SearchVideo).where(SearchVideo.search_id == search_id))
    )
    for row in rows:
        job = session.get(ProcessingJob, row.job_id) if row.job_id else None
        if row.status != SearchVideoStatus.failed:
            continue
        if job is not None and job.status not in (JobStatus.failed, JobStatus.canceled):
            continue
        adapter_name = (
            job.adapter_name
            if job is not None and job.adapter_name
            else (fallback_adapter or settings.vlm_adapter)
        )
        # Prefer the parameters the failed run actually used; fall back to the
        # ones recorded in the search scope for rows whose job is gone.
        if job is not None and job.params_json:
            params = json.loads(job.params_json)
        else:
            params = fallback_params
        # No idempotency key here: a deterministic key would make the loser of a
        # race reuse the winner's job, but two concurrent inserts of the same key
        # fail the unique constraint at flush time and poison the transaction.
        # The compare-and-swap below already guarantees one surviving job.
        if not eligible:
            # Retry inserts jobs referencing videos, not the parent dataset.
            # Serialize with dataset deletion before installing any replacements.
            dataset = lock_dataset(session, dataset_id)
            _require_access(session, principal, dataset)
            eligible = True
        new_job = enqueue_candidate_job(
            session,
            # A deletion may have won before we acquired the dataset lock.
            video=get_video_or_404(session, row.video_id),
            action=None,
            adapter_name=adapter_name,
            params=params,
            idempotency_key=None,
            max_attempts=settings.worker_max_attempts,
        )
        # Compare-and-swap: only the request that still sees the failed job this
        # row pointed at when it was read may install the replacement.
        claimed = session.execute(
            update(SearchVideo)
            .where(
                SearchVideo.id == row.id,
                SearchVideo.job_id == row.job_id,
                SearchVideo.status == SearchVideoStatus.failed,
            )
            .values(
                job_id=new_job.id,
                status=SearchVideoStatus.queued,
                error_message=None,
            )
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            # A concurrent retry already replaced this video, so the job this
            # request queued is orphaned.  Delete it -- but only if nothing
            # points at it, so a future change to the enqueue key cannot make
            # this cleanup break the winner's link.
            referenced = session.scalar(
                select(SearchVideo.id).where(SearchVideo.job_id == new_job.id)
            )
            if referenced is None:
                session.delete(new_job)
            session.expire(row)
            continue
        # The replaced job may have been interrupted after writing candidates.
        supersede_candidates(
            session, search_id=search_id, video_id=row.video_id, job_id=new_job.id
        )

    if not eligible:
        session.rollback()
        raise ApiError(
            409,
            "SEARCH_NOT_RETRYABLE",
            "this search has no failed or canceled videos to retry",
        )

    # Publish the reopened parent in the same commit as the conditional swaps.
    # This also handles a competing retry that won every swap.
    settle_searches(session, [search_id], commit=False)
    session.commit()
    # Reconcile a worker completion that raced the retry.
    settle_searches(session, [search_id])
    session.expire_all()
    search = _search_or_404(session, search_id)
    return _detail(session, search, principal)


def _extension_config(session: Session, search: Search) -> tuple[str, dict[str, object]]:
    """Use the recorded request, or recover one unambiguous configuration from old jobs."""
    scope = _load_scope(search.request_scope_json)
    if scope:
        name, params = scope.get("adapter_name"), scope.get("params")
        if isinstance(name, str) and name and isinstance(params, dict):
            return name, params
    else:
        jobs = session.execute(
            select(ProcessingJob.adapter_name, ProcessingJob.params_json)
            .join(SearchVideo, SearchVideo.job_id == ProcessingJob.id)
            .where(SearchVideo.search_id == search.id)
            .distinct()
        )
        recovered = None
        for adapter, raw in jobs:
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                break
            if not adapter or not isinstance(parsed, dict):
                break
            if recovered is not None and recovered != (adapter, parsed):
                break
            recovered = (adapter, parsed)
        else:
            if recovered is not None:
                return recovered
    raise ApiError(
        409, "SEARCH_CONFIGURATION_UNAVAILABLE",
        "Cannot determine the original model and parameters. Start a new search.",
    )


@router.post(
    "/datasets/{dataset_id}/searches/{search_id}/extend",
    response_model=SearchDetailOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def extend_search(
    dataset_id: int,
    search_id: int,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> SearchDetailOut:
    """Run an existing search on the dataset's videos it has not covered yet (DS-7 / PB-52).

    Each new video is queued with the prompt, adapter and parameters the search
    was created with, and joins the search as one more ``SearchVideo``; videos
    already in the search, finished or not, are left alone.  Their candidates
    join the same review queue.  A search without new videos answers
    ``409 SEARCH_UP_TO_DATE``, so a second click queues nothing twice.
    """
    search = _search_or_404(session, search_id)
    if search.dataset_id != dataset_id:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search_id} does not exist")
    # Take the dataset before the search. Deleting a video takes the exclusive
    # dataset lock before collecting affected searches, including new links.
    dataset = lock_dataset(session, dataset_id)
    _require_access(session, principal, dataset)
    search = session.scalar(
        select(Search).where(Search.id == search_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if search is None:
        raise ApiError(404, "SEARCH_NOT_FOUND", f"search {search_id} does not exist")
    videos = list(session.scalars(_new_videos_stmt(search).order_by(Video.id)))
    if not videos:
        session.rollback()
        raise ApiError(
            409, "SEARCH_UP_TO_DATE", "this search already covers every ready video of the dataset"
        )
    name, params = _extension_config(session, search)
    adapter = get_adapter(name, settings)
    for video in videos:
        job = enqueue_candidate_job(
            session,
            video=video,
            action=None,
            adapter_name=adapter.name,
            params=params,
            idempotency_key=None,
            max_attempts=settings.worker_max_attempts,
        )
        session.add(
            SearchVideo(
                search_id=search.id,
                video_id=video.id,
                job_id=job.id,
                status=SearchVideoStatus.queued,
            )
        )
    # Readers must never see queued jobs under a finished search. Reconcile
    # again after commit in case a worker finished another video concurrently.
    settle_searches(session, [search_id], commit=False)
    session.commit()
    logger.info(
        "search %s extended to %d new video(s) by %s",
        search_id,
        len(videos),
        principal.user.id if principal.user is not None else "api-token",
    )
    settle_searches(session, [search_id])
    session.expire_all()
    search = _search_or_404(session, search_id)
    return _detail(session, search, principal)


@router.get("/searches/{search_id}/candidates", response_model=list[CandidateOut])
def list_search_candidates(
    search_id: int,
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
    review_state: Literal["unreviewed", "reviewed"] | None = Query(default=None),
    verdict: Verdict | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[CandidateOut]:
    search = _search_or_404(session, search_id)
    _require_search_access(session, principal, search)

    # Only the caller's own annotation is projected.  Joining a second time for
    # filters would duplicate rows; the single viewer-filtered LEFT JOIN carries
    # both the filter and the serialized decision.
    statement = (
        select(Candidate, Annotation)
        .outerjoin(Annotation, viewer_join_condition(principal))
        .where(Candidate.search_id == search_id)
    )
    if review_state == "unreviewed":
        statement = statement.where(Annotation.id.is_(None))
    elif review_state == "reviewed":
        statement = statement.where(Annotation.id.is_not(None))
    if verdict is not None:
        statement = statement.where(Annotation.verdict == verdict)
    # ``Candidate.id`` breaks ties so the order is *total*: a page boundary that
    # falls inside a tie would otherwise repeat or skip rows between requests.
    statement = statement.order_by(
        Candidate.video_id,
        Candidate.start_seconds,
        Candidate.rank,
        Candidate.id,
    ).limit(limit).offset(offset)
    rows = session.execute(statement).all()
    clocks = viewer_clock_versions(session, [candidate.id for candidate, _ in rows], principal)
    return [
        candidate_out(candidate, annotation, clock_version=clocks.get(candidate.id, 0))
        for candidate, annotation in rows
    ]
