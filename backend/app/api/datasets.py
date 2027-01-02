"""Datasets and dataset membership (Sprint 3)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from ..access import DATASET_ADMIN_ASSIGNABLE_ROLES, lock_dataset
from ..config import Settings
from ..deps import (
    Principal,
    get_current_principal,
    get_db,
    probe_dep,
    require_roles,
    settings_dep,
    storage_dep,
)
from ..errors import ApiError
from ..models import (
    Annotation,
    Candidate,
    Dataset,
    DatasetExport,
    DatasetMembership,
    ExportStatus,
    JobStatus,
    ProcessingJob,
    Search,
    SearchStatus,
    User,
    UserRole,
    Video,
)
from ..schemas import (
    DatasetCreate,
    DatasetMemberAdd,
    DatasetMemberOut,
    DatasetOut,
    DatasetStats,
    VideoOut,
)
from ..services.media import MediaProbe
from ..services.pipeline import engine_job_key, feature_cache_key
from ..services.review import viewer_join_condition
from ..services.storage import LocalStorage
from ..services.storage_gc import flush_pending_deletions, record_deletions
from .auth import normalise_email
from .videos import ingest_video

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/datasets", tags=["datasets"])


def _get_dataset_or_404(session: Session, dataset_id: int) -> Dataset:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise ApiError(404, "DATASET_NOT_FOUND", f"dataset {dataset_id} does not exist")
    return dataset


def _is_member(session: Session, dataset_id: int, user_id: int | None) -> bool:
    if user_id is None:
        return False
    return (
        session.scalar(
            select(DatasetMembership).where(
                DatasetMembership.dataset_id == dataset_id,
                DatasetMembership.user_id == user_id,
            )
        )
        is not None
    )


def _require_access(session: Session, principal: Principal, dataset: Dataset) -> None:
    """Administrators see everything; everyone else needs a membership."""
    if principal.role == UserRole.administrator:
        return
    user_id = principal.user.id if principal.user is not None else None
    if not _is_member(session, dataset.id, user_id):
        # 404 rather than 403: do not reveal that an unassigned dataset exists.
        raise ApiError(404, "DATASET_NOT_FOUND", f"dataset {dataset.id} does not exist")


@router.post("", response_model=DatasetOut, status_code=status.HTTP_201_CREATED)
def create_dataset(
    payload: DatasetCreate,
    request: Request,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> Dataset:
    dataset = Dataset(
        name=payload.name.strip(),
        description=payload.description.strip(),
        created_by_id=principal.user.id if principal.user is not None else None,
    )
    session.add(dataset)
    session.flush()
    # A Dataset Administrator owns access to what they create.
    if principal.user is not None and principal.role == UserRole.dataset_admin:
        session.add(DatasetMembership(dataset_id=dataset.id, user_id=principal.user.id))
    session.commit()
    return dataset


def _visible_datasets(principal: Principal) -> Select[tuple[Dataset]]:
    stmt = select(Dataset)
    if principal.role != UserRole.administrator:
        user_id = principal.user.id if principal.user is not None else None
        stmt = stmt.join(DatasetMembership).where(DatasetMembership.user_id == user_id)
    return stmt


@router.get("", response_model=list[DatasetOut])
def list_datasets(
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
) -> list[Dataset]:
    return list(session.scalars(_visible_datasets(principal).order_by(Dataset.id.desc())))


@router.get("/stats", response_model=list[DatasetStats])
def dataset_stats(
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
) -> list[DatasetStats]:
    """Load card counts separately from names, with only the caller's own reviews."""
    videos = (
        select(func.count(Video.id))
        .where(Video.dataset_id == Dataset.id)
        .correlate(Dataset)
        .scalar_subquery()
    )
    stmt = (
        _visible_datasets(principal)
        .add_columns(
            videos,
            func.count(func.distinct(Search.id)),
            func.count(func.distinct(Candidate.id)),
            func.count(func.distinct(Annotation.candidate_id)),
        )
        .outerjoin(Search, Search.dataset_id == Dataset.id)
        .outerjoin(Candidate, Candidate.search_id == Search.id)
        .outerjoin(Annotation, viewer_join_condition(principal))
        .group_by(Dataset.id)
    )
    return [
        DatasetStats(deletion_etag=dataset.deletion_etag, videos=count, searches=searches,
                     total=total, reviewed=reviewed)
        for dataset, count, searches, total, reviewed in session.execute(stmt)
    ]


@router.get("/{dataset_id}", response_model=DatasetOut)
def get_dataset(
    dataset_id: int,
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
) -> Dataset:
    dataset = _get_dataset_or_404(session, dataset_id)
    _require_access(session, principal, dataset)
    return dataset


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    dataset_id: int,
    if_match: str | None = Header(default=None, alias="If-Match"),
    expected_videos: int | None = Query(default=None, ge=0),
    expected_searches: int | None = Query(default=None, ge=0),
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    """Delete a dataset with everything derived from it.

    Its videos, searches, candidates, review decisions, exports and memberships go
    with it (database cascades), and the stored files are queued for removal in
    the same transaction, as ``DELETE /videos/{id}`` does.  A dataset with a
    queued or running search or export answers ``409 DATASET_BUSY``: cancel the
    search or wait for it, then delete.  Members other than Administrators must
    have access to the dataset; Annotators never delete one.
    """
    dataset = lock_dataset(session, dataset_id, exclusive=True)
    _require_access(session, principal, dataset)
    if if_match is None:
        raise ApiError(428, "DATASET_PRECONDITION_REQUIRED", "Send the dataset deletion_etag in If-Match.")
    if if_match != dataset.deletion_etag:
        raise ApiError(412, "DATASET_CHANGED", "This dataset has changed. Reopen it before deleting.")

    # The browser confirms these counts. Check them under the same lock as
    # deletion so another upload cannot land between confirmation and removal.
    for model, expected in ((Video, expected_videos), (Search, expected_searches)):
        if expected is not None and expected != session.scalar(
            select(func.count(model.id)).where(model.dataset_id == dataset_id)
        ):
            raise ApiError(
                412, "DATASET_CHANGED",
                "The number of videos or searches changed. Check the updated counts and confirm again.",
            )

    video_ids = select(Video.id).where(Video.dataset_id == dataset_id)
    busy_searches = session.scalar(
        select(func.count()).select_from(Search).where(
            Search.dataset_id == dataset_id,
            Search.status.in_((SearchStatus.queued, SearchStatus.running)),
        )
    ) or 0
    busy_jobs = session.scalar(
        select(func.count()).select_from(ProcessingJob).where(
            ProcessingJob.video_id.in_(video_ids),
            ProcessingJob.status.in_((JobStatus.queued, JobStatus.running)),
        )
    ) or 0
    busy_exports = session.scalar(
        select(func.count()).select_from(DatasetExport).where(
            DatasetExport.dataset_id == dataset_id,
            DatasetExport.status.in_((ExportStatus.queued, ExportStatus.running)),
        )
    ) or 0
    if busy_searches or busy_jobs or busy_exports:
        session.rollback()
        raise ApiError(
            409,
            "DATASET_BUSY",
            "a search, video job or export is still queued or running",
            {"searches": busy_searches, "jobs": busy_jobs, "exports": busy_exports},
        )

    # Bound ORM memory and SQL parameters even for datasets with thousands of clips.
    # No commit between batches: a failed delete must roll back every cleanup intent.
    def queue(statement, tree_key=None) -> None:
        for batch in session.scalars(statement.execution_options(yield_per=500)).partitions(500):
            keys = batch if tree_key is None else (tree_key(item) for item in batch)
            record_deletions(session, keys=keys, reason="dataset", is_tree=tree_key is not None)
            session.flush()

    queue(select(Video.storage_key).where(Video.dataset_id == dataset_id))
    queue(select(Candidate.clip_storage_key).where(
        Candidate.video_id.in_(video_ids), Candidate.clip_storage_key.is_not(None)
    ))
    queue(select(DatasetExport.storage_key).where(
        DatasetExport.dataset_id == dataset_id, DatasetExport.storage_key.is_not(None)
    ))
    queue(select(ProcessingJob.id).where(ProcessingJob.video_id.in_(video_ids)), engine_job_key)
    queue(video_ids, feature_cache_key)

    # Export jobs also cascade through processing_jobs.export_id.
    session.delete(dataset)
    session.commit()
    logger.info("dataset %s deleted by %s", dataset_id,
                principal.user.id if principal.user is not None else "api-token")
    # The worker drains the durable queue. Never report a committed delete as failed
    # because the optional first sweep could not finish.
    try:
        flush_pending_deletions(session, storage, limit=32)
    except Exception:
        session.rollback()
        logger.warning("dataset %s cleanup deferred to the worker", dataset_id, exc_info=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{dataset_id}/members", response_model=list[DatasetMemberOut])
def list_members(
    dataset_id: int,
    # Requirements §2: only administrators and dataset administrators may see
    # the annotator/member roster; annotators must not enumerate member emails.
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> list[DatasetMemberOut]:
    dataset = _get_dataset_or_404(session, dataset_id)
    _require_access(session, principal, dataset)
    rows = session.execute(
        select(DatasetMembership, User)
        .join(User, User.id == DatasetMembership.user_id)
        .where(DatasetMembership.dataset_id == dataset.id)
        .order_by(DatasetMembership.id)
    ).all()
    return [
        DatasetMemberOut(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            created_at=membership.created_at,
        )
        for membership, user in rows
    ]


@router.post(
    "/{dataset_id}/members",
    response_model=DatasetMemberOut,
    status_code=status.HTTP_201_CREATED,
)
def add_member(
    dataset_id: int,
    payload: DatasetMemberAdd,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> DatasetMemberOut:
    dataset = lock_dataset(session, dataset_id)
    _require_access(session, principal, dataset)

    user: User | None = None
    if payload.user_id is not None:
        user = session.get(User, payload.user_id, with_for_update=True, populate_existing=True)
    elif payload.email:
        user = session.scalar(
            select(User)
            .where(User.email == normalise_email(payload.email))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        raise ApiError(422, "MEMBER_TARGET_REQUIRED", "provide user_id or email")
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "no user matches that id or email")

    # A Dataset Administrator can add the Dataset Administrators they invite, so they
    # can share a dataset; an Administrator opens every dataset and needs no row.
    if (
        principal.role == UserRole.dataset_admin
        and user.role not in DATASET_ADMIN_ASSIGNABLE_ROLES
    ):
        raise ApiError(
            403,
            "FORBIDDEN",
            "dataset administrators cannot add administrators",
        )
    if not user.is_active:
        raise ApiError(409, "ACCOUNT_DISABLED", "reactivate this account before adding it")
    if _is_member(session, dataset.id, user.id):
        raise ApiError(409, "MEMBER_EXISTS", "the user is already a member of this dataset")

    membership = DatasetMembership(dataset_id=dataset.id, user_id=user.id)
    session.add(membership)
    session.commit()
    return DatasetMemberOut(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        created_at=membership.created_at,
    )


@router.delete(
    "/{dataset_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_member(
    dataset_id: int,
    user_id: int,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
) -> Response:
    """Revoke a membership. The user's annotations are kept for the audit trail."""
    dataset = lock_dataset(session, dataset_id)
    _require_access(session, principal, dataset)

    membership = session.scalar(
        select(DatasetMembership).where(
            DatasetMembership.dataset_id == dataset.id,
            DatasetMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise ApiError(
            404, "MEMBER_NOT_FOUND", "the user is not a member of this dataset"
        )

    # Removal stays Annotator-only for a Dataset Administrator: access is by
    # membership alone, so letting peers remove each other would let one lock the
    # dataset's creator out. An Administrator removes Dataset Administrators.
    if principal.role == UserRole.dataset_admin:
        target = session.get(User, user_id)
        caller_id = principal.user.id if principal.user is not None else None
        if user_id == caller_id or target is None or target.role != UserRole.annotator:
            raise ApiError(
                403,
                "FORBIDDEN",
                "dataset administrators can only remove annotators",
            )

    session.delete(membership)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{dataset_id}/videos",
    response_model=VideoOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_dataset_video(
    dataset_id: int,
    file: UploadFile = File(..., description="Single-view RGB video (mp4/mov/m4v/webm/mkv)"),
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
    probe: MediaProbe = Depends(probe_dep),
    settings: Settings = Depends(settings_dep),
) -> Video:
    dataset = _get_dataset_or_404(session, dataset_id)
    _require_access(session, principal, dataset)
    return await ingest_video(
        file,
        subdir=f"videos/dataset-{dataset.id}",
        project_id=None,
        dataset_id=dataset.id,
        dataset_etag=dataset.deletion_etag,
        session=session,
        storage=storage,
        probe=probe,
        settings=settings,
    )


@router.get("/{dataset_id}/videos", response_model=list[VideoOut])
def list_dataset_videos(
    dataset_id: int,
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
) -> list[Video]:
    dataset = _get_dataset_or_404(session, dataset_id)
    _require_access(session, principal, dataset)
    return list(
        session.scalars(
            select(Video).where(Video.dataset_id == dataset_id).order_by(Video.id.desc())
        )
    )
