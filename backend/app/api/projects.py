"""Project and action-definition endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from ..adapters.registry import get_adapter
from ..config import Settings
from ..deps import (
    get_db,
    get_project_or_404,
    get_video_or_404,
    require_roles,
    settings_dep,
    storage_dep,
)
from ..errors import ApiError
from ..models import (
    ActionDefinition,
    Candidate,
    DatasetExport,
    ExportStatus,
    JobKind,
    JobStatus,
    ProcessingJob,
    Project,
    UserRole,
    Verdict,
    Video,
    VideoStatus,
)
from ..schemas import (
    ActionCreate,
    ActionOut,
    ActionUpdate,
    BatchJobCreate,
    JobOut,
    ProjectCreate,
    ProjectOut,
    ProjectStats,
    ProjectUpdate,
)
from ..services.pipeline import (
    engine_job_key,
    enqueue_candidate_job,
    feature_cache_key,
)
from ..services.review import latest_annotations_by_candidate
from ..services.storage import LocalStorage
from ..services.storage_gc import flush_pending_deletions, record_deletions

# The unscoped project/action API predates datasets and membership. Under
# VLM_AUTH_REQUIRED=true it is manager-only; open development and the static
# VLM_API_TOKEN profile still pass through fastapi's synthetic/static admin.
_legacy_manager = require_roles(UserRole.administrator, UserRole.dataset_admin)
router = APIRouter(tags=["projects"], dependencies=[Depends(_legacy_manager)])


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, session: Session = Depends(get_db)) -> Project:
    project = Project(name=payload.name, description=payload.description)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    session: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Project]:
    return list(
        session.scalars(
            select(Project)
            .order_by(Project.created_at.desc(), Project.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, session: Session = Depends(get_db)) -> Project:
    return get_project_or_404(session, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: int, payload: ProjectUpdate, session: Session = Depends(get_db)
) -> Project:
    project = get_project_or_404(session, project_id)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise ApiError(422, "INVALID_NAME", "project name must not be blank")
        project.name = name
    if payload.description is not None:
        project.description = payload.description
    session.commit()
    session.refresh(project)
    return project


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int,
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    project = get_project_or_404(session, project_id)
    video_keys = list(
        session.scalars(select(Video.storage_key).where(Video.project_id == project_id))
    )
    clip_keys = list(
        session.scalars(
            select(Candidate.clip_storage_key)
            .join(Video, Candidate.video_id == Video.id)
            .where(Video.project_id == project_id, Candidate.clip_storage_key.is_not(None))
        )
    )
    export_keys = list(
        session.scalars(
            select(DatasetExport.storage_key).where(
                DatasetExport.project_id == project_id, DatasetExport.storage_key.is_not(None)
            )
        )
    )
    video_ids = list(session.scalars(select(Video.id).where(Video.project_id == project_id)))
    job_ids = list(
        session.scalars(select(ProcessingJob.id).where(ProcessingJob.project_id == project_id))
    )
    # Queue the bytes for removal in this transaction: the commit below is the
    # point of no return, and a crash after it must still leave the cleanup
    # findable.  The fast flush afterwards is only an optimisation.
    keys = [*video_keys, *clip_keys, *export_keys]
    record_deletions(session, keys=keys, reason="project")
    tree_keys = [
        *(engine_job_key(job_id) for job_id in job_ids),
        *(feature_cache_key(video_id) for video_id in video_ids),
    ]
    record_deletions(session, keys=tree_keys, reason="project", is_tree=True)
    session.delete(project)
    session.commit()
    flush_pending_deletions(session, storage, keys=[*keys, *tree_keys])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/projects/{project_id}/stats", response_model=ProjectStats)
def project_stats(project_id: int, session: Session = Depends(get_db)) -> ProjectStats:
    get_project_or_404(session, project_id)

    def scalar(statement: object) -> int:
        return int(session.scalar(statement) or 0)  # type: ignore[arg-type]

    def candidate_count(*conditions: object) -> int:
        statement = (
            select(func.count(Candidate.id))
            .join(Video, Candidate.video_id == Video.id)
            .where(Video.project_id == project_id)
        )
        for condition in conditions:
            statement = statement.where(condition)  # type: ignore[arg-type]
        return scalar(statement)

    project_candidate_ids = list(
        session.scalars(
            select(Candidate.id)
            .join(Video, Candidate.video_id == Video.id)
            .where(Video.project_id == project_id)
        )
    )
    latest_decisions = [
        annotation
        for annotation, _count in latest_annotations_by_candidate(
            session, project_candidate_ids
        ).values()
        if annotation is not None
    ]
    reviewed_total = len(latest_decisions)
    true_positive = sum(
        1 for annotation in latest_decisions if annotation.verdict == Verdict.true_positive
    )
    false_positive = sum(
        1 for annotation in latest_decisions if annotation.verdict == Verdict.false_positive
    )
    total_candidates = candidate_count()
    jobs_running = int(
        session.scalar(
            select(func.count(ProcessingJob.id)).where(
                ProcessingJob.project_id == project_id,
                ProcessingJob.status.in_([JobStatus.queued, JobStatus.running]),
            )
        )
        or 0
    )
    jobs_failed = int(
        session.scalar(
            select(func.count(ProcessingJob.id)).where(
                ProcessingJob.project_id == project_id, ProcessingJob.status == JobStatus.failed
            )
        )
        or 0
    )
    exports_ready = int(
        session.scalar(
            select(func.count(DatasetExport.id)).where(
                DatasetExport.project_id == project_id,
                DatasetExport.status == ExportStatus.ready,
            )
        )
        or 0
    )
    return ProjectStats(
        videos_total=int(
            session.scalar(select(func.count(Video.id)).where(Video.project_id == project_id)) or 0
        ),
        videos_ready=int(
            session.scalar(
                select(func.count(Video.id)).where(
                    Video.project_id == project_id, Video.status == "ready"
                )
            )
            or 0
        ),
        candidates_total=total_candidates,
        reviewed_total=reviewed_total,
        true_positive_total=true_positive,
        false_positive_total=false_positive,
        unreviewed_total=total_candidates - reviewed_total,
        jobs_running=jobs_running,
        jobs_failed=jobs_failed,
        exports_ready=exports_ready,
    )


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #


@router.post(
    "/projects/{project_id}/actions",
    response_model=ActionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_action(
    project_id: int, payload: ActionCreate, session: Session = Depends(get_db)
) -> ActionDefinition:
    get_project_or_404(session, project_id)
    duplicate = session.scalar(
        select(ActionDefinition).where(
            ActionDefinition.project_id == project_id, ActionDefinition.name == payload.name
        )
    )
    if duplicate is not None:
        raise ApiError(
            409,
            "ACTION_NAME_TAKEN",
            f"an action named '{payload.name}' already exists in this project",
            {"action_id": duplicate.id},
        )
    action = ActionDefinition(
        project_id=project_id, name=payload.name, description=payload.description
    )
    session.add(action)
    session.commit()
    session.refresh(action)
    return action


@router.get("/projects/{project_id}/actions", response_model=list[ActionOut])
def list_actions(project_id: int, session: Session = Depends(get_db)) -> list[ActionDefinition]:
    get_project_or_404(session, project_id)
    return list(
        session.scalars(
            select(ActionDefinition)
            .where(ActionDefinition.project_id == project_id)
            .order_by(ActionDefinition.id.asc())
        )
    )


@router.post(
    "/projects/{project_id}/actions/{action_id}/jobs",
    response_model=list[JobOut],
    status_code=status.HTTP_202_ACCEPTED,
)
def create_action_jobs(
    project_id: int,
    action_id: int,
    payload: BatchJobCreate,
    session: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
) -> list[ProcessingJob]:
    """Queue one candidate job per video: all ready videos, or the listed ones."""
    get_project_or_404(session, project_id)
    action = session.get(ActionDefinition, action_id)
    if action is None:
        raise ApiError(404, "ACTION_NOT_FOUND", f"action {action_id} does not exist")
    if action.project_id != project_id:
        raise ApiError(409, "PROJECT_MISMATCH", "action belongs to a different project")

    if payload.video_ids is None:
        videos = list(
            session.scalars(
                select(Video)
                .where(Video.project_id == project_id, Video.status == VideoStatus.ready)
                .order_by(Video.id)
            )
        )
    else:
        videos = []
        for video_id in dict.fromkeys(payload.video_ids):  # de-duplicate, keep order
            video = get_video_or_404(session, video_id)
            if video.project_id != project_id:
                raise ApiError(409, "PROJECT_MISMATCH", f"video {video_id} is in another project")
            if video.status != VideoStatus.ready:
                raise ApiError(409, "VIDEO_NOT_READY", f"video {video_id} is not ready")
            videos.append(video)

    adapter = get_adapter(payload.adapter, settings)
    jobs = [
        enqueue_candidate_job(
            session,
            video=video,
            action=action,
            adapter_name=adapter.name,
            params=payload.params,
            idempotency_key=f"{idempotency_key}:{video.id}" if idempotency_key else None,
            max_attempts=settings.worker_max_attempts,
        )
        for video in videos
    ]
    session.commit()
    for job in jobs:
        session.refresh(job)
    return jobs


@router.patch("/actions/{action_id}", response_model=ActionOut)
def update_action(
    action_id: int, payload: ActionUpdate, session: Session = Depends(get_db)
) -> ActionDefinition:
    action = session.get(ActionDefinition, action_id)
    if action is None:
        raise ApiError(404, "ACTION_NOT_FOUND", f"action {action_id} does not exist")
    if payload.name is not None:
        # Mirror update_project: a whitespace-only name used to blank the
        # action and could trip uq_action_project_name with a 500.
        name = payload.name.strip()
        if not name:
            raise ApiError(422, "INVALID_NAME", "action name must not be blank")
        action.name = name
    if payload.description is not None:
        action.description = payload.description
    session.commit()
    session.refresh(action)
    return action


@router.delete("/actions/{action_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_action(
    action_id: int,
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    """Delete a prompt (a "search") with everything it produced.

    Its candidate jobs, candidates, review decisions (annotations cascade with their
    candidate), preview clips and engine work directories go with it, so no result
    is left without a search. A worker still running one of these jobs loses
    ownership at its next fence and drops its result (ADR-0001 lease).
    """
    action = session.get(ActionDefinition, action_id)
    if action is None:
        raise ApiError(404, "ACTION_NOT_FOUND", f"action {action_id} does not exist")

    job_ids = list(
        session.scalars(
            select(ProcessingJob.id).where(
                ProcessingJob.action_id == action_id,
                ProcessingJob.kind == JobKind.candidate_proposal,
            )
        )
    )
    candidate_filter = Candidate.action_id == action_id
    if job_ids:
        candidate_filter = or_(candidate_filter, Candidate.job_id.in_(job_ids))
    clip_keys = list(
        session.scalars(
            select(Candidate.clip_storage_key).where(
                candidate_filter, Candidate.clip_storage_key.is_not(None)
            )
        )
    )

    # Annotations are removed by the database cascade on candidates.
    session.execute(delete(Candidate).where(candidate_filter))
    if job_ids:
        session.execute(delete(ProcessingJob).where(ProcessingJob.id.in_(job_ids)))
    # Queue the removals in this transaction so a crash after the commit cannot
    # strand clip files or work dirs with no row left to name them.
    keys = list(filter(None, clip_keys))
    record_deletions(session, keys=keys, reason="action")
    tree_keys = [engine_job_key(job_id) for job_id in job_ids]
    record_deletions(session, keys=tree_keys, reason="action", is_tree=True)
    session.delete(action)
    session.commit()

    # Features stay: other searches on the video still use them.
    flush_pending_deletions(session, storage, keys=[*keys, *tree_keys])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
