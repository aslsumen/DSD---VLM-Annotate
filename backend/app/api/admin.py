"""Administrator-only endpoints: committed model benchmarks, the adapter-evaluation contract
and the Email page (delivery settings, queue, test email)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..deps import Principal, get_db, require_roles
from ..errors import ApiError
from ..models import UserRole
from ..schemas import EmailFailedCleared, EmailServiceOut, EmailTestOut, EmailTestRequest
from ..services.benchmarks import BenchmarkSnapshotError, get_benchmarks_summary
from ..services.mail import (
    clear_failed_emails,
    delivery_error,
    email_service_status,
    send_test_email,
)
from .auth import normalise_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/benchmarks")
def admin_benchmarks(
    principal: Principal = Depends(require_roles(UserRole.administrator)),
) -> dict[str, Any]:
    """Verified real-model KPIs, model audit, tuning caveat and plug-and-play contract.

    Served from the committed, PII-free snapshot so every fresh clone sees the same
    evidence; optional local `eval_results/benchmark_kpis/` runs are overlaid in a
    separate, allow-listed read-only list. Administrator role only (Dataset
    Administrators and Annotators receive 403).
    """
    try:
        return get_benchmarks_summary()
    except BenchmarkSnapshotError as exc:
        raise ApiError(503, "BENCHMARKS_UNAVAILABLE", str(exc)) from exc


# --------------------------------------------------------------------------- #
# Email page. The settings come from the environment (INSTALLATION_MANUAL 5.3)
# and cannot be changed here: the SMTP password stays out of the database, and a
# stolen Administrator session cannot route reset links through another server.
# --------------------------------------------------------------------------- #


@router.get("/email", response_model=EmailServiceOut)
def admin_email(
    request: Request,
    principal: Principal = Depends(require_roles(UserRole.administrator)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Delivery settings the API runs with (never the password) and the outbox state."""
    return email_service_status(session, request.app.state.settings)


@router.post("/email/test", response_model=EmailTestOut)
def admin_email_test(
    payload: EmailTestRequest,
    request: Request,
    principal: Principal = Depends(require_roles(UserRole.administrator)),
) -> EmailTestOut:
    """Send one email now, bypassing the queue, and report a safe diagnostic."""
    settings = request.app.state.settings
    if not settings.email_enabled:
        raise ApiError(
            409, "EMAIL_DISABLED", "email is disabled: set VLM_EMAIL_BACKEND (see INSTALLATION_MANUAL)"
        )
    to = normalise_email(payload.to, for_delivery=True)
    try:
        sender = send_test_email(settings, to)
    except Exception as exc:
        reason = delivery_error(exc)
        logger.warning("test email to %s failed: %s", to, reason)
        raise ApiError(502, "EMAIL_TEST_FAILED", reason) from None
    logger.info("test email processed for %s through %s", to, sender)
    return EmailTestOut(to=to, sender=sender)


@router.delete("/email/failed", response_model=EmailFailedCleared)
def admin_email_clear_failed(
    principal: Principal = Depends(require_roles(UserRole.administrator)),
    session: Session = Depends(get_db),
) -> EmailFailedCleared:
    """Remove given-up emails from the list. They hold no link; nothing is resent."""
    removed = clear_failed_emails(session)
    user_id = principal.user.id if principal.user else None
    logger.info("%s given-up email(s) cleared by user %s", removed, user_id)
    return EmailFailedCleared(removed=removed)
