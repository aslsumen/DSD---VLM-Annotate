"""Admin-only read endpoints: committed model benchmarks and the adapter-evaluation contract."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from ..deps import Principal, require_roles
from ..errors import ApiError
from ..models import UserRole
from ..services.benchmarks import BenchmarkSnapshotError, get_benchmarks_summary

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
