"""Health, capability discovery and adapter listing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from .. import __version__
from .. import db as db_module
from ..adapters.registry import list_adapters
from ..config import Settings
from ..deps import Principal, get_current_principal, settings_dep
from ..schemas import HealthOut

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthOut)
def health(request: Request) -> HealthOut:
    # The app's own settings: a test or embedding app may differ from the process default.
    settings: Settings = request.app.state.settings
    return HealthOut(
        app=settings.app_name,
        version=__version__,
        environment=settings.environment,
        # Dialect only: never expose a filesystem path or credentials on the
        # unauthenticated healthcheck route.
        database=db_module.engine.url.get_backend_name(),
        adapter=settings.vlm_adapter,
        email_delivery=settings.email_enabled,
    )


@router.get("/adapters")
def adapters(
    settings: Settings = Depends(settings_dep),
    _principal: Principal = Depends(get_current_principal),
) -> dict[str, object]:
    return {"adapters": list_adapters(settings), "default": settings.vlm_adapter}
