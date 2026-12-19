"""VideoJev-4B zero-shot grounding engine (``video_grounding/``) as a model adapter.

The engine is an optional, GPU-heavy install (``pip install -e ./video_grounding[videojev]``)
needed only in the worker process.  Everything engine-related is imported lazily so the
API process can register and list this adapter without torch.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import importlib.util
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import AdapterError, AdapterUnavailable, JobInterrupted, ProposalRequest, ProposedInterval

# One model backend per worker process, reused across jobs (loading takes tens of seconds).
_BACKENDS: dict[str | None, Any] = {}


def _engine_importable() -> bool:
    """True only when this Python environment can actually run the GPU engine."""
    try:
        return (
            importlib.util.find_spec("video_grounding") is not None
            and importlib.util.find_spec("torch") is not None
        )
    except (ImportError, ValueError):
        return False


def _engine_version() -> str:
    try:
        return importlib.metadata.version("video-grounding")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


class VideoJevAdapter:
    name = "videojev"
    requires_gpu = True
    # Returns every event the engine finds; zero events is a valid answer, not a failure.
    exhaustive = True
    staged = True  # emits engine stage events through ProposalRequest.on_stage

    def __init__(self, config_path: str | None = None) -> None:
        self._config_path = config_path
        self._engine_ready = _engine_importable()
        self.version = (
            f"videojev-4b-{_engine_version()}" if self._engine_ready else "videojev-4b-unavailable"
        )

    def is_available(self) -> bool:
        # The UI uses this flag to decide what a worker on this machine can run.
        # Advertising an engine that cannot be imported would enqueue jobs that
        # fail at execution with ADAPTER_UNAVAILABLE; the worker also keeps its
        # explicit AdapterUnavailable path for config changes after startup.
        if not self._engine_ready:
            return False
        return self._config_path is None or Path(self._config_path).is_file()

    def propose(self, request: ProposalRequest) -> list[ProposedInterval]:
        try:
            from video_grounding.adapters.base import make_backend
            from video_grounding.feature_cache import FeatureCache
            from video_grounding.models import Query
            from video_grounding.scheduler import ResumeMismatch, resume, run_scan
            from video_grounding.settings import Settings as EngineSettings
            from video_grounding.settings import load_settings
        except ImportError as exc:
            raise AdapterUnavailable(f"video_grounding engine is not installed: {exc}") from exc

        engine = load_settings(self._config_path) if self._config_path else EngineSettings()
        # The backend cuts its own preview clips, and the reviewer replaces Gemini verify.
        engine = engine.model_copy(
            update={
                "export": engine.export.model_copy(update={"cut_clips": False}),
                "verify": engine.verify.model_copy(update={"enabled": False}),
            }
        )
        work_dir = request.work_dir or Path(tempfile.mkdtemp(prefix="videojev-"))
        try:
            backend = _BACKENDS.get(self._config_path)
            if backend is None:
                backend = _BACKENDS[self._config_path] = make_backend(engine)
            # The backend is shared across jobs, so its cache is (re)set on every call.
            fc = engine.feature_cache
            max_bytes = int(fc.max_gb * 1e9)
            if fc.dir is None:
                backend.feature_cache = None
            elif request.feature_cache_dir:  # product: one dir per video under the data dir
                backend.feature_cache = FeatureCache(
                    request.feature_cache_dir.parent, max_bytes, subdir=request.feature_cache_dir.name
                )
            else:
                backend.feature_cache = FeatureCache(Path(fc.dir).expanduser(), max_bytes)
            kwargs: dict[str, Any] = {
                "backend": backend,
                "keep_loaded": True,
                "progress": request.progress,
                "on_stage": request.on_stage,
            }
            result = None
            if (work_dir / "job.sqlite").exists():
                try:
                    result = resume(work_dir, **kwargs)
                except ResumeMismatch:
                    shutil.rmtree(work_dir)  # config / model / video changed: start over
            if result is None:
                result = run_scan(
                    str(request.video_path),
                    [Query("q1", request.action_text)],
                    engine,
                    work_dir,
                    **kwargs,
                )
        except ImportError as exc:
            raise AdapterUnavailable(f"video_grounding dependency missing: {exc}") from exc
        except JobInterrupted:
            raise  # canceled / reclaimed: the model is fine, keep it cached for the next job
        except Exception as exc:  # CUDA OOM, decode errors, ... - retryable
            # Drop the cached backend so the retry starts from a clean GPU state.
            if (stale := _BACKENDS.pop(self._config_path, None)) is not None:
                with contextlib.suppress(Exception):
                    stale.unload()
            raise AdapterError(f"videojev engine failed: {type(exc).__name__}: {exc}") from exc

        incomplete = not result.get("scan_complete", True)
        return [
            ProposedInterval(
                start_seconds=float(event["event_start_sec"]),
                end_seconds=float(event["event_end_sec"]),
                score=float(event["raw_score_max"]),
                notes=", ".join(
                    [*event.get("review_reasons", []), *(["scan incomplete"] if incomplete else [])]
                ),
            )
            for event in result["events"]
        ]
