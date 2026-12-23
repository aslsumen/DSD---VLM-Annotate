"""Per-reviewer annotation projection and selection helpers.

Every authenticated reviewer owns an independent row per candidate.  Candidate
endpoints expose only the caller's own decision; the anonymous development
principal (auth disabled) maps to legacy rows whose ``reviewer_user_id`` is
NULL.  Exports, by contrast, deliberately consolidate all reviewers: the
exporter picks the latest saved decision per candidate with a deterministic
tie-break on annotation id.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import and_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import ScalarSelect

from ..deps import Principal
from ..models import Annotation, AnnotationClock, Candidate
from ..schemas import AnnotationOut, CandidateOut


def viewer_key(principal: Principal) -> int | None:
    """The reviewer id whose annotations this caller may see."""
    return principal.user.id if principal.user is not None else None


def viewer_condition(principal: Principal) -> ColumnElement[bool]:
    """Match only the caller's own annotation row (legacy NULL for dev)."""
    key = viewer_key(principal)
    return Annotation.reviewer_user_id.is_(None) if key is None else Annotation.reviewer_user_id == key


def viewer_join_condition(principal: Principal) -> ColumnElement[bool]:
    """ON predicate for ``Candidate LEFT JOIN Annotation`` filtered to the caller."""
    return and_(Annotation.candidate_id == Candidate.id, viewer_condition(principal))


def viewer_annotation(
    session: Session, candidate_id: int, principal: Principal
) -> Annotation | None:
    """The caller's own decision for one candidate, or None when unreviewed by them."""
    return session.scalar(
        select(Annotation).where(
            Annotation.candidate_id == candidate_id,
            viewer_condition(principal),
        )
    )


def viewer_clock_condition(principal: Principal) -> ColumnElement[bool]:
    """Match only this reviewer's monotonic (candidate, reviewer) clock row."""
    key = viewer_key(principal)
    return (
        AnnotationClock.reviewer_user_id.is_(None)
        if key is None
        else AnnotationClock.reviewer_user_id == key
    )


def viewer_clock_version(
    session: Session, candidate_id: int, principal: Principal
) -> int:
    """Latest version for this pair, even after the annotation row was cleared."""
    return int(
        session.scalar(
            select(AnnotationClock.review_version).where(
                AnnotationClock.candidate_id == candidate_id,
                viewer_clock_condition(principal),
            )
        )
        or 0
    )


def viewer_clock_versions(
    session: Session, candidate_ids: Iterable[int], principal: Principal
) -> dict[int, int]:
    ids = list(dict.fromkeys(candidate_ids))
    if not ids:
        return {}
    return {
        candidate_id: int(version or 0)
        for candidate_id, version in session.execute(
            select(AnnotationClock.candidate_id, AnnotationClock.review_version).where(
                AnnotationClock.candidate_id.in_(ids),
                viewer_clock_condition(principal),
            )
        )
    }


def annotation_out(annotation: Annotation | None) -> AnnotationOut | None:
    return AnnotationOut.model_validate(annotation) if annotation is not None else None


def candidate_out(
    candidate: Candidate,
    annotation: Annotation | None,
    *,
    clock_version: int = 0,
) -> CandidateOut:
    """Serialize a candidate from the caller's point of view.

    The API contract keeps ``CandidateOut.annotation`` and ``review_state``;
    they mean *this caller's* decision.  A different reviewer's row is never
    serialized here and therefore cannot leak through a list or detail read.
    """
    return CandidateOut(
        id=candidate.id,
        job_id=candidate.job_id,
        search_id=candidate.search_id,
        video_id=candidate.video_id,
        action_id=candidate.action_id,
        start_seconds=candidate.start_seconds,
        end_seconds=candidate.end_seconds,
        preview_start_seconds=candidate.preview_start_seconds,
        preview_end_seconds=candidate.preview_end_seconds,
        rank=candidate.rank,
        score=candidate.score,
        model_notes=candidate.model_notes,
        clip_status=candidate.clip_status,
        clip_error=candidate.clip_error,
        review_state="reviewed" if annotation is not None else "unreviewed",
        review_version=(
            annotation.review_version if annotation is not None else clock_version
        ),
        annotation=annotation_out(annotation),
    )


def latest_annotation(annotations: Iterable[Annotation]) -> Annotation | None:
    """Latest saved decision by ``updated_at`` (reviewed_at), tie-break highest id."""
    items = list(annotations)
    if not items:
        return None
    return max(items, key=lambda row: (row.updated_at, row.id))


def latest_annotation_id() -> ScalarSelect[int]:
    """Correlate to Candidate using the same tie-break as latest_annotation."""
    return (
        select(Annotation.id)
        .where(Annotation.candidate_id == Candidate.id)
        .order_by(Annotation.updated_at.desc(), Annotation.id.desc())
        .limit(1)
        .correlate(Candidate)
        .scalar_subquery()
    )


def latest_annotations_by_candidate(
    session: Session, candidate_ids: Iterable[int]
) -> dict[int, tuple[Annotation | None, int]]:
    """Map candidate id -> (latest annotation, total annotation count).

    Used by project stats. Avoids a join that would multiply items
    when several reviewers annotated the same candidate.
    """
    ids = list(dict.fromkeys(candidate_ids))
    grouped: dict[int, list[Annotation]] = {candidate_id: [] for candidate_id in ids}
    if ids:
        for row in session.scalars(
            select(Annotation).where(Annotation.candidate_id.in_(ids))
        ):
            grouped.setdefault(row.candidate_id, []).append(row)
    return {
        candidate_id: (latest_annotation(rows), len(rows))
        for candidate_id, rows in grouped.items()
    }
