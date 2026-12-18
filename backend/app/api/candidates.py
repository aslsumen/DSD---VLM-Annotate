"""Candidate review endpoints: queue, annotation upsert, clip playback and thumbnails."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal, NoReturn

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from ..access import dataset_for_candidate, enforce_candidate_access
from ..deps import (
    Principal,
    extractor_dep,
    get_db,
    get_media_principal,
    get_optional_principal,
    get_project_or_404,
    storage_dep,
)
from ..errors import ApiError
from ..frames import frame_span, snap_to_frames
from ..models import Annotation, Candidate, UserRole, Verdict, Video, utcnow
from ..schemas import AnnotationOut, AnnotationUpsert, CandidateOut
from ..services.media import FrameExtractor, MediaError
from ..services.storage import LocalStorage
from ..validation import validate_interval
from .files import range_file_response

router = APIRouter(tags=["candidates"])

#: Roles that may change a decision saved by somebody else (contract §4, D2).
_OVERRIDE_ROLES: tuple[UserRole, ...] = (UserRole.administrator, UserRole.dataset_admin)


def _enforce_review_ownership(
    session: Session,
    principal: Principal,
    candidate: Candidate,
    annotation: Annotation | None,
) -> None:
    """A saved decision belongs to the reviewer who saved it (contract §4).

    There is nothing to own on a first review, and three situations have no
    reviewer identity to compare against: development mode with authentication
    off, an anonymous caller on a legacy project row, and every project-owned
    row (their routes stay exactly as open as before the dataset cutover).
    """
    if annotation is None:
        return
    if not principal.is_authenticated or principal.user is None:
        return
    if dataset_for_candidate(session, candidate) is None:
        return
    if annotation.reviewer_user_id == principal.user.id:
        return
    if principal.role in _OVERRIDE_ROLES:
        return
    raise ApiError(
        403,
        "REVIEW_FORBIDDEN",
        "this decision was saved by another reviewer",
        {"owner": annotation.reviewer},
    )


def _review_etag(version: int) -> str:
    """The validator: the candidate's review counter, quoted as an ETag."""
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


def _current_annotation(session: Session, candidate_id: int) -> Annotation | None:
    """Read the decision by candidate id, never by a possibly expired object."""
    return session.scalar(
        select(Annotation).where(Annotation.candidate_id == candidate_id)
    )


def _current_version(session: Session, candidate_id: int) -> int | None:
    return session.scalar(
        select(Candidate.review_version).where(Candidate.id == candidate_id)
    )


def _is_plain_reviewer(principal: Principal) -> bool:
    """True when the caller may only touch decisions they saved themselves."""
    return (
        principal.is_authenticated
        and principal.user is not None
        and principal.role not in _OVERRIDE_ROLES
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


def _stale_write(annotation: Annotation | None) -> ApiError:
    """412 with the decision that won, or ``null`` when there is none (§5.1)."""
    current = (
        None
        if annotation is None
        else AnnotationOut.model_validate(annotation).model_dump(mode="json")
    )
    return ApiError(
        412,
        "REVIEW_STALE_WRITE",
        "the decision changed or no longer exists; reload it and try again",
        {"current": current},
    )


def _forbidden(annotation: Annotation) -> ApiError:
    return ApiError(
        403,
        "REVIEW_FORBIDDEN",
        "this decision was saved by another reviewer",
        {"owner": annotation.reviewer},
    )


def _raise_write_conflict(
    current: Annotation | None,
    current_version: int | None,
    principal: Principal,
    expected: str | None,
    *,
    owner_enforced: bool,
) -> NoReturn:
    """Explain why a guarded mutation matched no row (contract §5.1, §5.2)."""
    if current is None:
        if expected is not None:
            # The caller is updating a version that no longer exists: a clear
            # landed while the request was in flight.
            raise _stale_write(None)
        raise ApiError(
            409,
            "REVIEW_CONFLICT",
            "the decision was removed while it was being saved",
        )
    if expected is not None and (
        current_version is None or not _matches_version(expected, current_version)
    ):
        raise _stale_write(current)
    if (
        owner_enforced
        and _is_plain_reviewer(principal)
        and current.reviewer_user_id != principal.user.id
    ):
        raise _forbidden(current)
    raise _stale_write(current)


def _candidate_or_404(session: Session, candidate_id: int) -> Candidate:
    candidate = session.scalar(
        select(Candidate)
        .options(joinedload(Candidate.annotation))
        .where(Candidate.id == candidate_id)
    )
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", f"candidate {candidate_id} does not exist")
    return candidate


@router.get("/projects/{project_id}/candidates", response_model=list[CandidateOut])
def list_project_candidates(
    project_id: int,
    session: Session = Depends(get_db),
    video_id: int | None = Query(default=None),
    action_id: int | None = Query(default=None),
    review_state: Literal["unreviewed", "reviewed"] | None = Query(default=None),
    verdict: Verdict | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[Candidate]:
    get_project_or_404(session, project_id)
    statement = (
        select(Candidate)
        .join(Video, Candidate.video_id == Video.id)
        .options(selectinload(Candidate.annotation))
        .where(Video.project_id == project_id)
    )
    if video_id is not None:
        statement = statement.where(Candidate.video_id == video_id)
    if action_id is not None:
        statement = statement.where(Candidate.action_id == action_id)
    # ``annotations`` is joined at most once: joining it a second time for the
    # verdict filter emits the table twice and makes every column reference
    # ambiguous, so ``review_state`` + ``verdict`` together used to fail.
    if review_state == "unreviewed":
        statement = statement.outerjoin(
            Annotation, Annotation.candidate_id == Candidate.id
        ).where(Annotation.id.is_(None))
    elif review_state == "reviewed" or verdict is not None:
        statement = statement.join(Annotation, Annotation.candidate_id == Candidate.id)
    if verdict is not None:
        statement = statement.where(Annotation.verdict == verdict)
    # ``Candidate.id`` breaks ties so the order is total and paging is stable.
    statement = statement.order_by(
        Video.id, Candidate.start_seconds, Candidate.rank, Candidate.id
    ).limit(limit).offset(offset)
    # No dataset guard here: the query is pinned to ``Video.project_id == project_id``,
    # and a dataset video has ``project_id IS NULL``, so dataset rows cannot appear.
    return list(session.scalars(statement))


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(
    candidate_id: int,
    response: Response,
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> Candidate:
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    # The review UI reopens a decision after a reload; it needs the same token a
    # save would accept, so the detail response carries it (contract §5.1).
    if candidate.annotation is not None:
        response.headers["ETag"] = _review_etag(candidate.review_version)
    return candidate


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
) -> Candidate:
    candidate = _candidate_or_404(session, candidate_id)
    # Annotating is the annotator's job, so any member may write here; only the
    # dataset boundary is enforced, not a write role.  Whether *this* decision
    # may be changed is decided below, by its owner.
    enforce_candidate_access(session, principal, candidate)
    video = session.get(Video, candidate.video_id)
    if video is None:
        raise ApiError(409, "VIDEO_MISSING", "the candidate's video no longer exists")

    start, end = _corrected_bounds(payload, candidate, video)

    identifier = candidate.id
    annotation = candidate.annotation
    annotation_id = annotation.id if annotation is not None else None
    version = candidate.review_version
    # Legacy project-owned candidates keep their pre-cutover authorization: the
    # owner predicate below only applies where a dataset decides access.
    owner_enforced = dataset_for_candidate(session, candidate) is not None
    _enforce_review_ownership(session, principal, candidate, annotation)

    create_only = if_none_match is not None
    if create_only:
        if if_match is not None or len(if_none_match) != 1 or if_none_match[0].strip() != "*":
            raise ApiError(
                400, "INVALID_REVIEW_PRECONDITION",
                "send If-None-Match: * alone for a create-only save",
            )
        if annotation is not None:
            raise _stale_write(annotation)

    expected = _if_match_token(if_match)
    if expected is not None and (
        annotation is None or not _matches_version(expected, version)
    ):
        # The version the caller holds is not the current one: the decision was
        # cleared, changed by somebody else, or never saved.
        raise _stale_write(annotation)

    values: dict[str, object] = {
        "verdict": payload.verdict,
        "corrected_start_seconds": start,
        "corrected_end_seconds": end,
        "note": payload.note.strip(),
    }
    if principal.user is not None:
        values["reviewer_user_id"] = principal.user.id
        values["reviewer"] = principal.user.full_name
    else:
        # No session (development mode, or an anonymous legacy caller): the name
        # comes from the body and there is no account to point at.
        values["reviewer_user_id"] = None
        values["reviewer"] = payload.reviewer.strip() or "anonymous"

    now = utcnow()
    # Claim the next version first: the conditional bump is the compare-and-swap,
    # so two writers cannot both move the candidate forward.
    bump = (
        update(Candidate)
        .where(Candidate.id == identifier)
        .values(review_version=Candidate.review_version + 1)
    )
    if expected is not None or create_only:
        bump = bump.where(Candidate.review_version == version)
    if session.execute(bump).rowcount == 0:
        session.rollback()
        current = _current_annotation(session, identifier)
        if create_only:
            _enforce_review_ownership(session, principal, candidate, current)
            raise _stale_write(current)
        _raise_write_conflict(
            current,
            _current_version(session, identifier),
            principal,
            expected,
            owner_enforced=owner_enforced,
        )

    if annotation_id is not None:
        conditions = [Annotation.id == annotation_id, Annotation.candidate_id == identifier]
        if owner_enforced and _is_plain_reviewer(principal):
            # The owner condition travels with the mutation, so an override that
            # lands between the check above and this statement cannot be
            # overwritten by the previous owner.
            conditions.append(Annotation.reviewer_user_id == principal.user.id)
        outcome = session.execute(
            update(Annotation).where(*conditions).values(**values, updated_at=now)
        )
        if outcome.rowcount == 0:
            session.rollback()
            _raise_write_conflict(
                _current_annotation(session, identifier),
                _current_version(session, identifier),
                principal,
                expected,
                owner_enforced=owner_enforced,
            )
    else:
        created = Annotation(
            candidate_id=identifier,
            verdict=payload.verdict,
            created_at=now,
            updated_at=now,
        )
        for field, value in values.items():
            setattr(created, field, value)
        session.add(created)
        try:
            session.flush()
        except IntegrityError as exc:
            # Two first reviews of the same candidate raced on the unique
            # candidate_id.  Report the winner rather than a 500 (contract §5.2).
            session.rollback()
            concurrent = _current_annotation(session, identifier)
            if concurrent is None:
                raise
            if create_only:
                _enforce_review_ownership(session, principal, candidate, concurrent)
                raise _stale_write(concurrent) from exc
            raise ApiError(
                409,
                "REVIEW_CONFLICT",
                "another reviewer saved a decision for this candidate at the same time",
                {
                    "current": AnnotationOut.model_validate(concurrent).model_dump(
                        mode="json"
                    )
                },
            ) from exc

    session.commit()
    session.expire_all()
    refreshed = _candidate_or_404(session, identifier)
    _set_review_headers(
        response,
        refreshed.review_version,
        reviewed=refreshed.annotation is not None,
        expected="*" if create_only else expected,
    )
    return refreshed


@router.delete("/candidates/{candidate_id}/annotation", status_code=status.HTTP_204_NO_CONTENT)
def delete_annotation(
    candidate_id: int,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = Depends(get_optional_principal),
    session: Session = Depends(get_db),
) -> Response:
    candidate = _candidate_or_404(session, candidate_id)
    enforce_candidate_access(session, principal, candidate)
    annotation = candidate.annotation
    annotation_id = annotation.id if annotation is not None else None
    version = candidate.review_version
    owner_enforced = dataset_for_candidate(session, candidate) is not None
    _enforce_review_ownership(session, principal, candidate, annotation)
    expected = _if_match_token(if_match)
    if annotation_id is not None:
        if expected is not None and not _matches_version(expected, version):
            raise _stale_write(annotation)
        bump = (
            update(Candidate)
            .where(Candidate.id == candidate_id)
            .values(review_version=Candidate.review_version + 1)
        )
        if expected is not None:
            bump = bump.where(Candidate.review_version == version)
        if session.execute(bump).rowcount == 0:
            session.rollback()
            _raise_write_conflict(
                _current_annotation(session, candidate_id),
                _current_version(session, candidate_id),
                principal,
                expected,
                owner_enforced=owner_enforced,
            )
        conditions = [Annotation.id == annotation_id, Annotation.candidate_id == candidate_id]
        if owner_enforced and _is_plain_reviewer(principal):
            conditions.append(Annotation.reviewer_user_id == principal.user.id)
        outcome = session.execute(delete(Annotation).where(*conditions))
        if outcome.rowcount == 0:
            session.rollback()
            current = _current_annotation(session, candidate_id)
            if current is not None:
                _raise_write_conflict(
                    current,
                    _current_version(session, candidate_id),
                    principal,
                    expected,
                    owner_enforced=owner_enforced,
                )
        else:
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
