# backend/app/adapters/ — model adapter boundary

The worker knows only the `VLMAdapter` protocol; model details must not leak into the API, DB or UI.

## Files

| File | Role |
|---|---|
| `__init__.py` | Protocol and data types: `VLMAdapter` (`name`, `version`, `requires_gpu`, `is_available()`, `propose(ProposalRequest) -> list[ProposedInterval]`), `ProposalRequest` (includes `work_dir`, `progress`, `feature_cache_dir`), `ProposedInterval`; exceptions `AdapterError` (retryable), `AdapterUnavailable` (not retryable), `InvalidProposal`, `JobInterrupted` |
| `registry.py` | `get_adapter(name, settings)` (unknown → 422 `UNKNOWN_ADAPTER`, unavailable → 409 `ADAPTER_UNAVAILABLE`); `list_adapters` (`GET /api/v1/adapters`) |
| `mock.py` | `MockTemporalAdapter`: deterministic, seeded, never looks at pixels; used by CI and the default config; the UI shows a banner on mock candidates and the export manifest is marked `provenance=mock` |
| `videojev.py` | `VideoJevAdapter`: wraps the `video_grounding/` engine (see that directory's AGENTS.md) |
| `qwen.py` | `Qwen25VLAdapter` (`qwen2.5-vl`): **registered stub only**, `is_available()` is always False, `propose` raises `AdapterUnavailable` |

## Adding an adapter

Implement the protocol → register it in `registry._build` → write a test in `tests/` with a fake engine (see `tests/test_videojev.py`; no torch dependency).

## Conventions and pitfalls

- `JobInterrupted` comes from the `progress` callback (the job was canceled or reaped by another worker) and **must be re-raised unchanged**; do not let a generic `except Exception` swallow it.
- Resumable engines use `request.work_dir` (stable per job id, reused on retry) to resume from a checkpoint; `feature_cache_dir` is one directory per video and is cleaned up by the backend when the video is deleted.
- An adapter with `exhaustive = True` means "return every occurrence" and zero results are legal; when not declared (default False), zero results fail the job.
- `videojev`'s `is_available()` **only checks that the config file exists**, so the API process can enqueue without the engine installed; a worker without the engine fails with `ADAPTER_UNAVAILABLE`. All engine-related imports are lazy inside `propose`.
- `videojev` caches the model backend in-process per config path (`_BACKENDS`; loading takes tens of seconds) and drops the cache on failure to reset GPU state; it forces `export.cut_clips=false` and `verify.enabled=false` (the backend cuts preview clips itself, and the reviewer replaces Gemini verification).
- Returned intervals are clamped to the video duration uniformly by `pipeline._run_candidate_job`; adapters need not handle boundaries themselves.
