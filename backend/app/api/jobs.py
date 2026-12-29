"""Processing-job endpoints: status, retry, cancel and candidate listing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import (
    DATASET_WRITE_ROLES,
    dataset_for_job,
    enforce_job_access,
    filter_visible_jobs,
    lock_dataset,
)
from ..deps import (
    Principal,
    get_current_principal,
    get_db,
    get_job_or_404,
    get_optional_principal,
    get_project_or_404,
)
from ..models import Annotation, Candidate, JobStatus, ProcessingJob
from ..schemas import CandidateOut, JobOut
from ..services.pipeline import cancel_job, retry_job
from ..services.review import (
    candidate_out,
    viewer_clock_versions,
    viewer_join_condition,
)

router = APIRouter(tags=["jobs"])


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(
    principal: Principal = Depends(get_current_principal),
    session: Session = Depends(get_db),
    project_id: int | None = Query(default=None),
    video_id: int | None = Query(default=None),
    action_id: int | None = Query(default=None),
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ProcessingJob]:
    statement = select(ProcessingJob).order_by(ProcessingJob.id.desc())
    if project_id is not None:
        get_project_or_404(session, project_id)
        statement = statement.where(ProcessingJob.project_id == project_id)
    if video_id is not None:
        statement = statement.where(ProcessingJob.video_id == video_id)
    if action_id is not None:
        statement = statement.where(ProcessingJob.action_id == action_id)
    if status_filter is not None:
        statement = statement.where(ProcessingJob.status == status_filter)
    # Unfiltered, this is a global list: hide dataset jobs the caller cannot see.
    visible = []
    while len(visible) < limit:
        page = list(session.scalars(statement.limit(limit)))
        visible.extend(filter_visible_jobs(session, principal, page))
        if len(page) < limit:
            break
        statement = statement.where(ProcessingJob.id < page[-1].id)
    return visible[:limit]


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> ProcessingJob:
    job = get_job_or_404(session, job_id)
    enforce_job_access(session, principal, job)
    return job


@router.post("/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
def retry(
    job_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> ProcessingJob:
    job = get_job_or_404(session, job_id)
    enforce_job_access(session, principal, job, allowed_roles=DATASET_WRITE_ROLES)
    dataset = dataset_for_job(session, job)
    if dataset is not None:
        lock_dataset(session, dataset.id)
    return retry_job(session, job)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel(
    job_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> ProcessingJob:
    job = get_job_or_404(session, job_id)
    enforce_job_access(session, principal, job, allowed_roles=DATASET_WRITE_ROLES)
    return cancel_job(session, job)


@router.get("/jobs/{job_id}/candidates", response_model=list[CandidateOut])
def job_candidates(
    job_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> list[CandidateOut]:
    job = get_job_or_404(session, job_id)
    enforce_job_access(session, principal, job)
    rows = session.execute(
        select(Candidate, Annotation)
        .outerjoin(Annotation, viewer_join_condition(principal))
        .where(Candidate.job_id == job_id)
        .order_by(Candidate.rank.asc())
    ).all()
    clocks = viewer_clock_versions(session, [candidate.id for candidate, _ in rows], principal)
    return [
        candidate_out(candidate, annotation, clock_version=clocks.get(candidate.id, 0))
        for candidate, annotation in rows
    ]
