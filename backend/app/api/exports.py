"""Dataset export endpoints."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import enforce_export_access, lock_dataset
from ..config import Settings
from ..deps import (
    Principal,
    get_db,
    get_optional_principal,
    get_project_or_404,
    require_roles,
    settings_dep,
    storage_dep,
)
from ..errors import ApiError
from ..models import DatasetExport, ExportStatus, JobStatus, ProcessingJob, UserRole
from ..schemas import ExportCreate, ExportCreated, ExportOut, JobOut
from ..services.pipeline import enqueue_export_job
from ..services.storage import LocalStorage
from ..services.storage_gc import flush_pending_deletions, record_deletions
from .datasets import _get_dataset_or_404, _require_access
from .files import range_file_response

router = APIRouter(tags=["exports"])

_dataset_exporter = require_roles(UserRole.administrator, UserRole.dataset_admin)


def _export_out(export: DatasetExport, storage: LocalStorage) -> ExportOut:
    out = ExportOut.model_validate(export)
    out.has_file = bool(export.storage_key and storage.exists(export.storage_key))
    return out


@router.post(
    "/projects/{project_id}/exports",
    response_model=ExportCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_export(
    project_id: int,
    payload: ExportCreate,
    _principal: Principal = Depends(_dataset_exporter),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
    settings: Settings = Depends(settings_dep),
) -> ExportCreated:
    project = get_project_or_404(session, project_id)
    export, job = enqueue_export_job(
        session,
        project=project,
        include_unreviewed=payload.include_unreviewed,
        include_rejected=payload.include_rejected,
        format=payload.format,
        max_attempts=settings.worker_max_attempts,
    )
    session.commit()
    return ExportCreated(export=_export_out(export, storage), job=JobOut.model_validate(job))


@router.get("/projects/{project_id}/exports", response_model=list[ExportOut])
def list_exports(
    project_id: int,
    _principal: Principal = Depends(_dataset_exporter),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> list[ExportOut]:
    get_project_or_404(session, project_id)
    exports = session.scalars(
        select(DatasetExport)
        .where(DatasetExport.project_id == project_id)
        .order_by(DatasetExport.id.desc())
    )
    return [_export_out(export, storage) for export in exports]


@router.post(
    "/datasets/{dataset_id}/exports",
    response_model=ExportCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_dataset_export(
    dataset_id: int,
    payload: ExportCreate,
    principal: Principal = Depends(_dataset_exporter),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
    settings: Settings = Depends(settings_dep),
) -> ExportCreated:
    # Serialize the pending lookup and insert. PostgreSQL KEY SHARE alone
    # lets two creators observe the same missing export. Release before cutting.
    dataset = lock_dataset(session, dataset_id, exclusive=True)
    _require_access(session, principal, dataset)
    # A repeated click or a second tab joins the export already being built.
    pending = session.scalar(
        select(DatasetExport).where(
            DatasetExport.dataset_id == dataset_id,
            DatasetExport.include_unreviewed == payload.include_unreviewed,
            DatasetExport.include_rejected == payload.include_rejected,
            DatasetExport.format == payload.format,
            DatasetExport.status.in_((ExportStatus.queued, ExportStatus.running)),
        )
    )
    pending_job = pending and session.scalar(
        select(ProcessingJob).where(ProcessingJob.export_id == pending.id)
    )
    if pending_job is not None:
        response = ExportCreated(
            export=_export_out(pending, storage), job=JobOut.model_validate(pending_job)
        )
        session.commit()
        return response
    export, job = enqueue_export_job(
        session,
        dataset=dataset,
        include_unreviewed=payload.include_unreviewed,
        include_rejected=payload.include_rejected,
        format=payload.format,
        max_attempts=settings.worker_max_attempts,
    )
    session.commit()
    return ExportCreated(export=_export_out(export, storage), job=JobOut.model_validate(job))


@router.get("/datasets/{dataset_id}/exports", response_model=list[ExportOut])
def list_dataset_exports(
    dataset_id: int,
    principal: Principal = Depends(_dataset_exporter),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> list[ExportOut]:
    dataset = _get_dataset_or_404(session, dataset_id)
    _require_access(session, principal, dataset)
    exports = session.scalars(
        select(DatasetExport)
        .where(DatasetExport.dataset_id == dataset_id)
        .order_by(DatasetExport.id.desc())
    )
    return [_export_out(export, storage) for export in exports]


@router.get("/exports/{export_id}", response_model=ExportOut)
def get_export(
    export_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> ExportOut:
    export = session.get(DatasetExport, export_id)
    if export is None:
        raise ApiError(404, "EXPORT_NOT_FOUND", f"export {export_id} does not exist")
    enforce_export_access(session, principal, export)
    return _export_out(export, storage)


@router.delete("/exports/{export_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_export(
    export_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    export = session.get(DatasetExport, export_id)
    if export is None:
        raise ApiError(404, "EXPORT_NOT_FOUND", f"export {export_id} does not exist")
    enforce_export_access(session, principal, export)
    if export.status == "running":
        raise ApiError(409, "EXPORT_RUNNING", "a running export cannot be deleted")
    key = export.storage_key
    job = session.scalar(select(ProcessingJob).where(ProcessingJob.export_id == export.id))
    if job is not None:
        session.delete(job)
    # Queue before the commit: the archive key would otherwise be lost the
    # moment the row goes, and a crash would strand the file for ever.
    record_deletions(session, keys=[key], reason="export")
    session.delete(export)
    session.commit()
    flush_pending_deletions(session, storage, keys=[key])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: int,
    request: Request,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    export = session.get(DatasetExport, export_id)
    if export is None:
        raise ApiError(404, "EXPORT_NOT_FOUND", f"export {export_id} does not exist")
    enforce_export_access(session, principal, export)
    if export.status != "ready" or not export.storage_key:
        raise ApiError(
            409,
            "EXPORT_NOT_READY",
            "the export is not ready for download",
            {"status": export.status.value},
        )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return range_file_response(
        storage.path_for(export.storage_key),
        request,
        media_type="application/zip",
        filename=(
            f"vlm-annotate-dataset-{export.dataset_id}-{stamp}.zip"
            if export.dataset_id is not None
            else f"vlm-annotate-project-{export.project_id}-{stamp}.zip"
        ),
        attachment=True,
    )


__all__ = ["JobStatus", "router"]
