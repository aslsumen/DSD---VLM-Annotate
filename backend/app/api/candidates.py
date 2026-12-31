"""Candidate review endpoints: queue, independent annotations, clip playback and thumbnails."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..access import enforce_candidate_access, lock_dataset
from ..db import reserve_sqlite_writer
from ..deps import (
    Principal,
    extractor_dep,
    get_db,
    get_media_principal,
    get_optional_principal,
    get_project_or_404,
    require_roles,
    storage_dep,
)
from ..errors import ApiError
from ..frames import frame_span, snap_to_frames
from ..models import Annotation, AnnotationClock, Candidate, UserRole, Verdict, Video, utcnow
from ..schemas import AnnotationOut, AnnotationUpsert, CandidateOut
from ..services.media import FrameExtractor, MediaError
from ..services.review import (
    candidate_out,
    viewer_annotation,
    viewer_clock_version,
    viewer_clock_versions,
    viewer_condition,
    viewer_join_condition,
)
from ..services.storage import LocalStorage
from ..validation import validate_interval
from .files import range_file_response

router = APIRouter(tags=["candidates"])


def _enforce_review_ownership(
    session: Session,
    principal: Principal,
    candidate: Candidate,
    annotation: Annotation | None,
) -> None:
    """Compatibility seam around reading one reviewer's row.

    Independent annotations need no cross-user 403: another reviewer's row is
    simply invisible.  The function remains as a no-op seam used by race tests
    to pause after the row read and simulate a concurrent clear/save.
    """
    return None


def _review_etag(version: int) -> str:
    """The validator for one reviewer's decision, quoted as an ETag."""
    return f'"{version}"'


def _if_match_token(raw: str | None) -> str | None:
    """The precondition value, without weak prefix or quotes."""
    if not raw:
        return None
    token = raw.strip()
    if token.startswith("W/"):
        token = token[2:].strip()
    if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
        token = token[1:-1]
    return token or None


def _matches_version(token: str, version: int) -> bool:
    return token == str(version)


def _stale_write(annotation: Annotation | None) -> ApiError:
    """412 with the caller's own current decision, or ``null`` when absent."""
    current = (
        None
        if annotation is None
        else AnnotationOut.model_validate(annotation).model_dump(mode="json")
    )
    return ApiError(
        412,
        "REVIEW_STALE_WRITE",
        "your decision changed or no longer exists; reload it and try again",
        {"current": current},
    )


def _set_review_headers(
    response: Response,
    version: int,
    *,
    reviewed: bool,
    expected: str | None,
) -> None:
    if expected is None:
        response.headers["X-Review-Precondition"] = "optional"
    if reviewed:
        response.headers["ETag"] = _review_etag(version)


def _candidate_or_404(session: Session, candidate_id: int) -> Candidate:
    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", f"candidate {candidate_id} does not exist")
    return candidate


def _hold_review_scope(session: Session, candidate: Candidate) -> None:
    """Keep the candidate's dataset from being deleted until this review write commits.

    The caller reserves the SQLite writer before its first read, so a dataset
    deletion is either fully visible to the request (404) or waits for it. On
    PostgreSQL this takes the shared dataset lock every dataset writer takes; a
    deletion that committed after the candidate was read surfaces here as 404
    instead of a foreign key error at insert time.
    """
    video = session.get(Video, candidate.video_id)
    if video is None or video.dataset_id is None:
        return
    try:
        lock_dataset(session, video.dataset_id)
    except ApiError as exc:
        if exc.code != "DATASET_NOT_FOUND":
            raise
        raise ApiError(
            404, "CANDIDATE_NOT_FOUND", f"candidate {candidate.id} does not exist"
        ) from exc


def _clock_condition(principal: Principal):
    """Match only this reviewer's monotonic annotation clock row."""
    key = principal.user.id if principal.user is not None else None
    return (
        AnnotationClock.reviewer_user_id.is_(None)
        if key is None
        else AnnotationClock.reviewer_user_id == key
    )


def _viewer_clock(
    session: Session, candidate_id: int, principal: Principal
) -> AnnotationClock | None:
    return session.scalar(
        select(AnnotationClock).where(
            AnnotationClock.candidate_id == candidate_id,
            _clock_condition(principal),
        )
    )


def _set_clock_version(
    session: Session, candidate_id: int, principal: Principal, version: int
) -> None:
    """Persist the next version on the pair's clock (creating it when absent)."""
    outcome = session.execute(
        update(AnnotationClock)
        .where(
            AnnotationClock.candidate_id == candidate_id,
            _clock_condition(principal),
        )
        .values(review_version=version)
    )
    if outcome.rowcount == 0:
        session.add(
            AnnotationClock(
                candidate_id=candidate_id,
                reviewer_user_id=principal.user.id if principal.user is not None else None,
                review_version=version,
            )
        )


def _lost_update(
    session: Session, candidate_id: int, principal: Principal, expected: str | None
) -> ApiError:
    current = viewer_annotation(session, candidate_id, principal)
    if expected is not None or current is None:
        return _stale_write(current)
    return ApiError(
        409,
        "REVIEW_CONFLICT",
        "your decision changed at the same time; reload it and try again",
        {"current": AnnotationOut.model_validate(current).model_dump(mode="json")},
    )


@router.get("/projects/{project_id}/candidates", response_model=list[CandidateOut])
def list_project_candidates(
    project_id: int,
    principal: Principal = Depends(
        require_roles(UserRole.administrator, UserRole.dataset_admin)
    ),
    session: Session = Depends(get_db),
    video_id: int | None = Query(default=None),
    action_id: int | None = Query(default=None),
    review_state: Literal["unreviewed", "reviewed"] | None = Query(default=None),
    verdict: Verdict | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[CandidateOut]:
    get_project_or_404(session, project_id)
    statement = (
        select(Candidate, Annotation)
        .join(Video, Candidate.video_id == Video.id)
        .outerjoin(Annotation, viewer_join_condition(principal))
        .where(Video.project_id == project_id)
    )
    if video_id is not None:
        statement = statement.where(Candidate.video_id == video_id)
    if action_id is not None:
        statement = statement.where(Candidate.action_id == action_id)
    if review_state == "unreviewed":
        statement = statement.where(Annotation.id.is_(None))
    elif review_state == "reviewed":
        statement = statement.where(Annotation.id.is_not(None))
    if verdict is not None:
        statement = statement.where(Annotation.verdict == verdict)
    statement = statement.order_by(
        Video.id, Candidate.start_seconds, Candidate.rank, Candidate.id
    ).limit(limit).offset(offset)
    rows = session.execute(statement).all()
    clocks = viewer_clock_versions(session, [candidate.id for candidate, _ in rows], principal)
    return [
        candidate_out(candidate, annotation, clock_version=clocks.get(candidate.id, 0))
        for candidate, annotation in rows
    ]


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(
    candidate_id: int,
    response: Response,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> CandidateOut:
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    annotation = viewer_annotation(session, candidate_id, principal)
    if annotation is not None:
        response.headers["ETag"] = _review_etag(annotation.review_version)
    return candidate_out(
        candidate,
        annotation,
        clock_version=viewer_clock_version(session, candidate_id, principal),
    )


def _corrected_bounds(
    payload: AnnotationUpsert, candidate: Candidate, video: Video
) -> tuple[float | None, float | None]:
    """Validate the reviewer's corrected interval and, for frame-accurate videos, snap it.

    Frame mode (``frame_count`` set): both bounds snap to frame edges with the shared
    rule in ``app/frames.py``, the last frame clamps to ``frame_count - 1`` and the
    interval must hold at least one frame.  A correction that lands on the same frames
    as the model proposal is no correction, so it is stored as none (the proposal's
    seconds are not on frame edges; storing them snapped would mark an untouched
    candidate as adjusted in every export).
    """
    if payload.corrected_start_seconds is None:
        return None, None
    assert payload.corrected_end_seconds is not None  # guaranteed by schema validator
    fps, frame_count = video.fps, video.frame_count
    try:
        if not fps or frame_count is None:
            return validate_interval(
                payload.corrected_start_seconds,
                payload.corrected_end_seconds,
                video.duration_seconds,
            )
        # The last frame may end a few ms after the 10 ms-precision duration; an end
        # less than half a frame past it still names frame_count and is clamped below.
        limit = max(video.duration_seconds or 0.0, (frame_count + 0.5) / fps)
        start, end = validate_interval(
            payload.corrected_start_seconds, payload.corrected_end_seconds, limit
        )
    except ValueError as exc:
        raise ApiError(422, "INVALID_CORRECTED_INTERVAL", str(exc)) from exc
    snapped = snap_to_frames(start, end, fps, frame_count)
    if snapped is None:
        raise ApiError(
            422,
            "INVALID_CORRECTED_INTERVAL",
            "the corrected interval must contain at least one whole frame",
        )
    if frame_span(*snapped, fps, frame_count) == frame_span(
        candidate.start_seconds, candidate.end_seconds, fps, frame_count
    ):
        return None, None
    return snapped


@router.put("/candidates/{candidate_id}/annotation", response_model=CandidateOut)
def upsert_annotation(
    candidate_id: int,
    payload: AnnotationUpsert,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    if_none_match: list[str] | None = Header(default=None, alias="If-None-Match"),
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> CandidateOut:
    """Create or update *this reviewer's* decision; other reviewers are untouched."""
    reserve_sqlite_writer(session)
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    _hold_review_scope(session, candidate)
    video = session.get(Video, candidate.video_id)
    if video is None:
        raise ApiError(409, "VIDEO_MISSING", "the candidate's video no longer exists")

    start, end = _corrected_bounds(payload, candidate, video)
    annotation = viewer_annotation(session, candidate_id, principal)
    _enforce_review_ownership(session, principal, candidate, annotation)
    version = annotation.review_version if annotation is not None else 0

    create_only = if_none_match is not None
    if create_only:
        if if_match is not None or len(if_none_match) != 1 or if_none_match[0].strip() != "*":
            raise ApiError(
                400,
                "INVALID_REVIEW_PRECONDITION",
                "send If-None-Match: * alone for a create-only save",
            )
        if annotation is not None:
            raise _stale_write(annotation)

    expected = _if_match_token(if_match)
    if expected is not None and (annotation is None or not _matches_version(expected, version)):
        # The caller's held version is not its current version: this reviewer
        # cleared/changed the decision (or never saved it).  Another reviewer's
        # row is a different record and never causes this precondition failure.
        raise _stale_write(annotation)

    viewer = principal.user.id if principal.user is not None else None
    values: dict[str, object] = {
        "verdict": payload.verdict,
        "corrected_start_seconds": start,
        "corrected_end_seconds": end,
        "note": payload.note.strip(),
        "reviewer_user_id": viewer,
        "reviewer": (
            principal.user.full_name
            if principal.user is not None
            else (payload.reviewer.strip() or "anonymous")
        ),
    }
    now = utcnow()

    if annotation is not None:
        # Atomic compare-and-swap on this annotation row only.  No candidate-wide
        # counter is touched, so independent annotators can never invalidate one
        # another's ETag.
        conditions = [
            Annotation.id == annotation.id,
            Annotation.candidate_id == candidate_id,
            viewer_condition(principal),
            Annotation.review_version == annotation.review_version,
        ]
        new_version = annotation.review_version + 1
        outcome = session.execute(
            update(Annotation)
            .where(*conditions)
            .values(**values, review_version=new_version, updated_at=now)
        )
        if outcome.rowcount == 0:
            session.rollback()
            raise _lost_update(session, candidate_id, principal, expected)
        _set_clock_version(session, candidate_id, principal, new_version)
    else:
        clock = _viewer_clock(session, candidate_id, principal)
        new_version = (clock.review_version if clock is not None else 0) + 1
        _set_clock_version(session, candidate_id, principal, new_version)
        created = Annotation(
            candidate_id=candidate_id,
            review_version=new_version,
            created_at=now,
            updated_at=now,
            **values,
        )
        session.add(created)
        try:
            session.flush()
        except IntegrityError as exc:
            # Same reviewer racing two first saves (the unique key is
            # candidate_id + reviewer_user_id).  Report the existing decision,
            # never another user's.
            session.rollback()
            concurrent = viewer_annotation(session, candidate_id, principal)
            if concurrent is None:
                # A new attempt of the search replaced this unreviewed candidate.
                _candidate_or_404(session, candidate_id)
                raise
            if create_only:
                raise _stale_write(concurrent) from exc
            raise ApiError(
                409,
                "REVIEW_CONFLICT",
                "another save for your reviewer account was recorded at the same time; reload it",
                {"current": AnnotationOut.model_validate(concurrent).model_dump(mode="json")},
            ) from exc

    session.commit()
    session.expire_all()
    refreshed = _candidate_or_404(session, candidate_id)
    current = viewer_annotation(session, candidate_id, principal)
    _set_review_headers(
        response,
        current.review_version if current is not None else 0,
        reviewed=current is not None,
        expected="*" if create_only else expected,
    )
    return candidate_out(
        refreshed,
        current,
        clock_version=viewer_clock_version(session, candidate_id, principal),
    )


@router.delete("/candidates/{candidate_id}/annotation", status_code=status.HTTP_204_NO_CONTENT)
def delete_annotation(
    candidate_id: int,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> Response:
    """Clear only *this reviewer's* decision; decisions by others stay intact."""
    reserve_sqlite_writer(session)
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    _hold_review_scope(session, candidate)
    annotation = viewer_annotation(session, candidate_id, principal)
    _enforce_review_ownership(session, principal, candidate, annotation)
    expected = _if_match_token(if_match)
    if annotation is not None:
        if expected is not None and not _matches_version(expected, annotation.review_version):
            raise _stale_write(annotation)
        new_version = annotation.review_version + 1
        conditions = [
            Annotation.id == annotation.id,
            Annotation.candidate_id == candidate_id,
            viewer_condition(principal),
            Annotation.review_version == annotation.review_version,
        ]
        outcome = session.execute(delete(Annotation).where(*conditions))
        if outcome.rowcount == 0:
            session.rollback()
            raise _lost_update(session, candidate_id, principal, expected)
        _set_clock_version(session, candidate_id, principal, new_version)
        session.commit()
    result = Response(status_code=status.HTTP_204_NO_CONTENT)
    if expected is None:
        result.headers["X-Review-Precondition"] = "optional"
    return result


@router.get("/candidates/{candidate_id}/clip")
def candidate_clip(
    candidate_id: int,
    request: Request,
    principal: Principal = Depends(get_media_principal),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
) -> Response:
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    if not candidate.clip_storage_key:
        raise ApiError(
            404,
            "CLIP_NOT_AVAILABLE",
            "no preview clip has been generated for this candidate",
            {"clip_status": candidate.clip_status.value, "error": candidate.clip_error},
        )
    return range_file_response(
        storage.path_for(candidate.clip_storage_key),
        request,
        media_type="video/mp4",
        filename=f"candidate-{candidate.id}.mp4",
    )


@router.get("/candidates/{candidate_id}/thumbnail")
def candidate_thumbnail(
    candidate_id: int,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
    storage: LocalStorage = Depends(storage_dep),
    extractor: FrameExtractor = Depends(extractor_dep),
) -> Response:
    """One JPEG frame from the middle of the candidate interval.

    Extracted per request and cached by the browser (``Cache-Control``) rather
    than on disk: a thumbnail file under ``clips/`` would be collected by the
    orphan sweep, which only keeps keys recorded on a Candidate row.
    """
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    video = session.get(Video, candidate.video_id)
    if video is None:
        raise ApiError(404, "VIDEO_NOT_FOUND", "the candidate's video no longer exists")

    at = (candidate.start_seconds + candidate.end_seconds) / 2
    # Duration is always probed before a job runs, so the fallback only guards a
    # row written outside the normal pipeline.
    at = min(max(at, 0.0), video.duration_seconds) if video.duration_seconds else max(at, 0.0)

    with tempfile.TemporaryDirectory(prefix="thumb-") as workspace:
        destination = Path(workspace) / "frame.jpg"
        try:
            extractor.extract_frame(storage.path_for(video.storage_key), destination, at)
        except MediaError as exc:
            raise ApiError(
                404,
                "THUMBNAIL_NOT_AVAILABLE",
                "no thumbnail could be extracted for this candidate",
                {"error": exc.code},
            ) from exc
        payload = destination.read_bytes()

    return Response(
        content=payload,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=86400",
            "ETag": f'"{candidate.id}"',
        },
    )


__all__ = ["AnnotationOut", "router"]
