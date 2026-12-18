"""Job orchestration: scan -> refine -> export, with crash-safe resume. SQLite is the source of truth.

A permanently failed window is never read as "no event": it becomes a coverage gap and makes
events.json `scan_complete` false.
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from . import fusion, persistence as P, refinement
from .adapters.base import make_backend
from .models import BackendOOM, Query, VideoInfo, Window
from .verifier import QUESTION_ID
from .sampler import plan_windows
from .settings import Settings, config_hash, dump_settings, load_settings
from .stages import StageCallback, StageEvent

_CACHE_SOURCES = ("memory", "disk")  # raw_response["feature_source"] values that mean "no re-encoding"


class ResumeMismatch(ValueError):
    """Config, model revision or source video changed since the job was created."""


@dataclass
class _Job:
    out: Path
    conn: object
    job_id: str
    info: VideoInfo
    settings: Settings
    chash: str
    queries: list[Query]
    revision: str
    video: str
    backend: object = None
    verifier: object = None
    timings: dict = field(default_factory=dict)
    progress: Callable[[float], None] | None = None
    last_progress: float = 0.0
    on_stage: StageCallback | None = None
    started_mono: float = field(default_factory=time.perf_counter)


@dataclass
class _Stats:
    """Counters of one stage in this run; see StageEvent for what each one means."""

    total: int = 0
    done: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    cut_s: float = 0.0
    model_s: float = 0.0
    cache_hits: int = 0
    oom_retries: int = 0
    pass_no: int = 0
    query_index: int = 0
    query_count: int = 0

    def event(self, stage: str, phase: str, empty: bool = False) -> StageEvent:
        return StageEvent(stage, phase, self.total, self.done, self.processed, self.skipped, self.failed,
                          round(self.cut_s, 3), round(self.model_s, 3), self.cache_hits, self.oom_retries,
                          self.pass_no, self.query_index, self.query_count, empty)


@dataclass
class _Outcome:
    """What one (window, query) grounding call did."""

    failed: bool = False
    oom_retries: int = 0
    cache_hit: bool = False


def _emit(on_stage: StageCallback | None, event: StageEvent) -> None:
    """Deliver a stage event on the calling thread. Never call this from inside a ``try/except Exception``:
    the receiver may raise to cancel the job, and that must stop the job, not become a failed window."""
    if on_stage:
        on_stage(event)


def _write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False))
    os.replace(tmp, path)


def _wid(profile: str, i: int, s: float, e: float) -> str:
    return f"w{i:05d}" if profile == "coarse" else f"r_{round(s * 1000)}_{round(e * 1000)}"


def _coarse_windows(job: _Job) -> list[Window]:
    c = job.settings.coarse
    return [Window(_wid("coarse", i, s, e), s, e, "", s, c.fps, c.max_frames, "coarse")
            for i, (s, e) in enumerate(plan_windows(job.info.duration_sec, c.window_seconds, c.stride_seconds))]


def _refine_windows(job: _Job, tiles: list[tuple[float, float]]) -> list[Window]:
    r = job.settings.refine
    return [Window(_wid("refine", 0, s, e), s, e, "", s, r.fps, r.max_frames, "refine") for s, e in tiles]


def _key(job: _Job, q: Query, w: Window) -> str:
    return P.window_key(job.job_id, q.query_id, w.source_start_sec, w.source_end_sec, w.sampling_profile, job.revision)


def _ground_one(job: _Job, q: Query, w: Window) -> _Outcome:
    """Ground one window for one query, with the OOM ladder and the retry loop. Emits no stage events: the
    caller does, outside the ``except Exception`` below."""
    conn, st, key = job.conn, job.settings, _key(job, q, w)
    out = _Outcome()
    row = P.get_window(conn, key)
    if row is None:
        P.add_window(conn, key, job.job_id, q.query_id, w, job.revision)
        row = P.get_window(conn, key)
    if row["state"] in P.DONE:
        return out
    mf, attempts = min(w.max_frames, row["max_frames"]), row["attempts"]
    P.update_window(conn, key, clip_path=w.clip_path, clip_origin_sec=w.clip_origin_sec)
    while True:
        P.update_window(conn, key, state="running", max_frames=mf)
        try:
            res = job.backend.ground(replace(w, max_frames=mf), q.query_id, q.text)
        except BackendOOM as e:
            lower = next((v for v in st.retry.oom_ladder if v < mf), None)
            if lower is None:
                P.update_window(conn, key, state="permanent_failed", error=f"OOM at {mf} frames, ladder exhausted: {e}")
                out.failed = True
                return out
            P.log_oom(conn, key, mf, lower)
            out.oom_retries += 1
            mf = lower
        except Exception as e:  # noqa: BLE001  (BaseException = crash/interrupt: leave "running" for resume)
            attempts += 1
            err = f"{type(e).__name__}: {e}"
            if attempts >= st.retry.max_attempts:
                P.update_window(conn, key, state="permanent_failed", attempts=attempts, error=err)
                out.failed = True
                return out
            P.update_window(conn, key, state="retryable_failed", attempts=attempts, error=err)
        else:
            if job.info.fps:  # backend can't know source fps; nearest-frame sampling error ≤ half a frame
                res.raw_response.setdefault("timestamp_error_sec", 0.5 / job.info.fps)
            P.save_prediction(conn, key, res)
            out.cache_hit = res.raw_response.get("feature_source") in _CACHE_SOURCES
            return out


def _report(job: _Job, fraction: float) -> None:
    """Progress in [0, 1]; runs on the calling thread, so an exception from the callback aborts the job."""
    fraction = max(fraction, job.last_progress)  # monotonic: phases and Stage-C passes never move the bar back
    job.last_progress = fraction
    if job.progress:
        job.progress(fraction)


# Display-only phase weights, calibrated from measured timings (scan ~45%, refine ~55% of wall time with verify
# off). They only shape the progress bar; they never affect results.
def _phase_ends(job: _Job) -> tuple[float, float]:
    """(scan_end, refine_end) as fractions of the whole job; verify, when enabled, gets the remaining slice."""
    return (0.4, 0.85) if job.settings.verify.enabled else (0.45, 1.0)


def _ground_all(job: _Job, windows: list[Window], queries: list[Query], on_window=None,
                stage: str | None = None, stats: _Stats | None = None) -> None:
    """Windows outer, queries inner: one clip / one encoding per window serves every query.

    on_window(done, total) runs after each window, including ones already done on resume. With `stage` set,
    a StageEvent tick precedes it, so the backend's stage write rides on the float-progress commit that
    on_window triggers."""
    stats = stats if stats is not None else _Stats()
    stats.total, stats.done = len(windows), 0
    if stage and windows:
        _emit(job.on_stage, stats.event(stage, "tick"))  # batch start: lets the UI show the new pass at once
    for i, w in enumerate(windows, 1):
        rows = {q.query_id: P.get_window(job.conn, _key(job, q, w)) for q in queries}
        todo = [q for q in queries if (rows[q.query_id] or {"state": ""})["state"] not in P.DONE]
        failed = any((rows[q.query_id] or {}).get("state") == "permanent_failed" for q in queries)
        if todo and job.backend.needs_clip:
            from . import cutter

            name = f"{w.sampling_profile}_{round(w.source_start_sec * 1000)}_{round(w.source_end_sec * 1000)}.mp4"
            path = job.out / "windows" / name
            path.parent.mkdir(exist_ok=True)
            t0 = time.perf_counter()
            origin = cutter.cut_window_clip(job.video, w.source_start_sec, w.source_end_sec, str(path), job.info)
            stats.cut_s += time.perf_counter() - t0
            w = replace(w, clip_path=str(path), clip_origin_sec=origin)
        for q in todo:
            t0 = time.perf_counter()
            res = _ground_one(job, q, w)
            stats.model_s += time.perf_counter() - t0  # one span per call: OOM retries are inside it, not added on top
            stats.oom_retries += res.oom_retries
            stats.cache_hits += res.cache_hit
            failed = failed or res.failed
        if todo and job.backend.needs_clip:  # drop our temp clip; resume re-cuts unfinished windows
            path.unlink(missing_ok=True)
        stats.done = i
        stats.processed += bool(todo)
        stats.skipped += not todo
        stats.failed += failed
        if stage:
            _emit(job.on_stage, stats.event(stage, "tick"))
        if on_window:
            on_window(i, len(windows))


def _events(job: _Job, q: Query, profile: str | None = None, settings: Settings | None = None):
    return fusion.events_for_query(P.load_pairs(job.conn, q.query_id, profile), q,
                                   duration=job.info.duration_sec, settings=settings or job.settings,
                                   model_revision=job.revision, config_hash=_hash(job, settings))


def _hash(job: _Job, settings: Settings | None) -> str:
    return job.chash if settings is None else config_hash(settings)


def _scan(job: _Job) -> None:
    P.set_job_state(job.conn, job.job_id, "scanning")
    end = _phase_ends(job)[0]
    windows, stats = _coarse_windows(job), _Stats()
    stats.total = len(windows)
    _emit(job.on_stage, stats.event("scanning", "start"))
    _ground_all(job, windows, job.queries, lambda done, total: _report(job, end * done / total), "scanning", stats)
    _emit(job.on_stage, stats.event("scanning", "end", empty=not windows))


def _refine(job: _Job) -> None:
    P.set_job_state(job.conn, job.job_id, "refining")
    st = job.settings
    stats = _Stats(query_count=len(job.queries))
    _emit(job.on_stage, stats.event("refining", "start"))
    if not st.refine.enabled:
        _emit(job.on_stage, stats.event("refining", "end", empty=True))
        return
    lo, hi = _phase_ends(job)
    for n, q in enumerate(job.queries):
        stats.query_index = n
        a = lo + (hi - lo) * n / len(job.queries)  # this query's equal slice [a, b] of the refine phase
        b = lo + (hi - lo) * (n + 1) / len(job.queries)
        spans = refinement.plan_spans(_events(job, q, "coarse"), job.info.duration_sec,
                                      coarse=st.coarse, refine=st.refine)
        tiles = [t for sp in spans for t in refinement.tile(sp.start, sp.end, st.refine.window_seconds)]
        # the initial tile batch fills the first 80% of the slice, Stage-C passes creep through the rest, never past b
        stats.pass_no = 1
        _ground_all(job, _refine_windows(job, tiles), [q],
                    lambda done, total: _report(job, a + 0.8 * (b - a) * done / total), "refining", stats)
        for _ in range(64):  # Stage C; terminates because each pass grows a span toward max_span_seconds
            tiles, spans = refinement.extend_spans(spans, _events(job, q), job.info.duration_sec,
                                                   refine=st.refine, grid_seconds=st.fusion.grid_seconds)
            if not tiles:
                break
            base = job.last_progress  # each pass covers half of what is left of the slice
            stats.pass_no += 1
            _ground_all(job, _refine_windows(job, tiles), [q],
                        lambda done, total, base=base: _report(job, base + 0.5 * (b - base) * done / total),
                        "refining", stats)
        _report(job, b)
    _emit(job.on_stage, stats.event("refining", "end", empty=stats.processed + stats.skipped == 0))


def _verdict_key(e, model: str) -> str:
    return f"{e.query_id}|{round(e.clip_start_sec * 1e6)}|{round(e.clip_end_sec * 1e6)}|{model}|{QUESTION_ID}"


def _verify(job: _Job) -> None:
    """Stage V: ask Gemini whether each event clip really shows the query. Verdicts are cached in SQLite."""
    if not job.settings.verify.enabled:
        return
    P.set_job_state(job.conn, job.job_id, "verifying")
    per_query = [(q, _events(job, q, None, job.settings)) for q in job.queries]
    total = sum(len(evs) for _, evs in per_query)
    stats = _Stats(total=total)
    _emit(job.on_stage, stats.event("verifying", "start"))
    _verify_events(job, per_query, total, stats)
    _emit(job.on_stage, stats.event("verifying", "end", empty=total == 0))


def _verify_events(job: _Job, per_query: list, total: int, stats: _Stats) -> None:
    done, lo = 0, _phase_ends(job)[1]
    for q, evs in per_query:
        for e in evs:
            stats.done = stats.processed = done  # events verified so far
            _emit(job.on_stage, stats.event("verifying", "tick"))
            _report(job, lo + (1 - lo) * done / total)
            done += 1
            key = _verdict_key(e, job.settings.verify.model)
            if P.get_verdict(job.conn, key) is not None:
                continue
            try:
                v = job.verifier.verify(job.video, job.info, e.clip_start_sec, e.clip_end_sec, q.text)
            except Exception as exc:  # stays unverified: export flags it "not_verified", resume retries it
                print(f"verify {e.event_id} failed: {exc}", file=sys.stderr)
                if 429 in (getattr(exc, "code", None), getattr(exc, "status_code", None)):  # quota still exhausted after the SDK's retries
                    print("verify stopped: Gemini quota exhausted; resume the job later", file=sys.stderr)
                    return
                continue
            P.save_verdict(job.conn, key, v)


def _export(job: _Job, settings: Settings | None = None) -> dict:
    """Re-fuse stored predictions and write every output. Makes no model calls."""
    P.set_job_state(job.conn, job.job_id, "exporting")
    st = settings or job.settings
    t0 = time.perf_counter()
    gaps = P.coverage_gaps(job.conn)
    all_events, rejected, qdocs = [], [], []
    for q in job.queries:
        evs = sorted(_events(job, q, None, st), key=lambda e: -e.raw_score_max)  # reviewers see likely ones first
        if st.verify.enabled:  # Gemini only removes refined events; unverified ones stay for the reviewer
            for e in evs:
                e.verdict = P.get_verdict(job.conn, _verdict_key(e, st.verify.model))
                if e.verdict is None:
                    e.needs_review = True
                    e.review_reasons.append("not_verified")
            rejected += [e for e in evs if e.verdict and not e.verdict["present"]]
            evs = [e for e in evs if not (e.verdict and not e.verdict["present"])]
        if st.export.cut_clips:
            from . import cutter

            for e in evs:
                rel = f"clips/{e.event_id}.mp4"
                path = job.out / rel
                if not path.exists():
                    path.parent.mkdir(exist_ok=True)
                    cutter.export_event_clip(job.video, e.clip_start_sec, e.clip_end_sec, str(path), job.info,
                                             crf=st.export.crf, preset=st.export.preset)
                    if "first_clip_s" not in job.timings:
                        job.timings["first_clip_s"] = round(time.perf_counter() - job.started_mono, 3)
                e.clip_path = rel
                P.add_artifact(job.conn, path, "clip", rel)
        all_events += evs
        qdocs.append({"query_id": q.query_id, "query": q.text,
                      "warnings": ["unsupported_modality_warning"] if fusion.unsupported_modality(q.text) else [],
                      "scan_complete": not any(g["query_id"] == q.query_id for g in gaps)})
    P.save_events(job.conn, all_events)
    doc = {"job_id": job.job_id, "video": job.video, "video_duration_sec": job.info.duration_sec,
           "backend": st.runtime.backend, "model_id": P.first_model_id(job.conn) or st.model.id,
           "model_revision": job.revision, "scan_complete": not gaps, "queries": qdocs,
           "events": [e.__dict__ for e in all_events], "coverage_gaps": gaps}
    if st.verify.enabled:
        doc["rejected_events"] = [e.__dict__ for e in rejected]  # audit trail; no clips are cut for these
    _write_json(job.out / "events.json", doc)
    P.write_predictions_jsonl(job.conn, job.out / "window_predictions.jsonl", st.runtime.backend)
    for name, kind in (("events.json", "events"), ("window_predictions.jsonl", "predictions")):
        P.add_artifact(job.conn, job.out / name, kind, name)
    job.timings["export_s"] = round(time.perf_counter() - t0, 3)
    job.timings["total_s"] = round(time.perf_counter() - job.started_mono, 3)
    _write_json(job.out / "manifest.json", {
        "job_id": job.job_id, "video": job.video, "video_fingerprint": job.info.fingerprint,
        "model_id": doc["model_id"], "model_revision": job.revision, "config_hash": config_hash(st),
        "python": sys.version.split()[0], "numpy": np.__version__, "timings": job.timings})
    _write_json(job.out / "metrics.json", {**P.stats(job.conn), "timings": job.timings,
                                           "coverage_gaps": len(gaps), "events": len(all_events)})
    P.set_job_state(job.conn, job.job_id, "completed")
    return doc


def _continue(job: _Job, keep_loaded: bool = False) -> dict:
    P.reset_running(job.conn, job.job_id)
    job.started_mono = time.perf_counter()
    try:
        if job.settings.verify.enabled and job.verifier is None:  # fail on a missing key before hours of scanning
            from .verifier import GeminiVerifier

            job.verifier = GeminiVerifier(job.settings.verify)
        t_load = time.perf_counter()
        job.backend.load()
        job.timings["model_load_s"] = round(time.perf_counter() - t_load, 3)
        _emit(job.on_stage, StageEvent("preparing", "end"))
        for name, fn in (("scan_s", _scan), ("refine_s", _refine), ("verify_s", _verify)):
            t0 = time.perf_counter()
            fn(job)
            job.timings[name] = round(time.perf_counter() - t0, 3)
        _emit(job.on_stage, StageEvent("finalizing", "start"))
        doc = _export(job)
        _emit(job.on_stage, StageEvent("finalizing", "end"))
        _report(job, 1.0)
        return doc
    except Exception:
        P.set_job_state(job.conn, job.job_id, "failed")
        raise
    except BaseException:  # KeyboardInterrupt / process-level crash: resumable
        P.set_job_state(job.conn, job.job_id, "paused")
        raise
    finally:
        if not keep_loaded:
            job.backend.unload()


def run_scan(video: str, queries: list[Query], settings: Settings, out_dir: str | Path, *,
             video_info: VideoInfo | None = None, backend=None, job_id: str | None = None,
             keep_loaded: bool = False, verifier=None,
             progress: Callable[[float], None] | None = None, on_stage: StageCallback | None = None) -> dict:
    _emit(on_stage, StageEvent("preparing", "start"))  # probe + backend load; the model may already be loaded
    out = Path(out_dir)
    if (out / "job.sqlite").exists():
        raise FileExistsError(f"{out} already holds a job; use resume")
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.yaml").write_text(dump_settings(settings))
    backend = backend or make_backend(settings)
    conn = P.connect(out / "job.sqlite")
    job_id = job_id or "job-" + time.strftime("%Y%m%d-%H%M%S")
    if video_info is None:
        from . import probe

        video_info = probe.probe_video(video)
    chash = config_hash(settings)
    P.create_job(conn, job_id, video, video_info, chash, backend.model_revision, queries)
    job = _Job(out, conn, job_id, video_info, settings, chash, queries, backend.model_revision, video, backend,
               verifier, progress=progress, on_stage=on_stage)
    return _continue(job, keep_loaded)


def _open(out_dir: str | Path, backend=None, video_info: VideoInfo | None = None, check: bool = True) -> _Job:
    out = Path(out_dir)
    conn = P.connect(out / "job.sqlite")
    row = P.get_job(conn)
    settings = load_settings(out / "config.yaml")
    if check:
        if config_hash(settings) != row["config_hash"]:
            raise ResumeMismatch("config.yaml changed since the job was created; start a new job")
        backend = backend or make_backend(settings)
        if backend.model_revision != row["model_revision"]:
            raise ResumeMismatch(f"model revision {backend.model_revision} != job {row['model_revision']}")
        if video_info is None:
            from . import probe

            video_info = probe.probe_video(row["video"])
        if video_info.fingerprint != row["video_fingerprint"]:
            raise ResumeMismatch("source video changed since the job was created; start a new job")
    return _Job(out, conn, row["job_id"], row["video_info"], settings,
                row["config_hash"], row["queries"], row["model_revision"], row["video"], backend)


def resume(out_dir: str | Path, *, backend=None, video_info: VideoInfo | None = None,
           keep_loaded: bool = False, verifier=None, progress: Callable[[float], None] | None = None,
           on_stage: StageCallback | None = None) -> dict:
    _emit(on_stage, StageEvent("preparing", "start"))
    job = _open(out_dir, backend, video_info)
    job.verifier, job.progress, job.on_stage = verifier, progress, on_stage
    return _continue(job, keep_loaded)


def export(out_dir: str | Path, *, high: float | None = None, low: float | None = None) -> dict:
    """No model calls: re-fuse stored predictions (optionally with new thresholds) and re-export."""
    job = _open(out_dir, check=False)
    st = job.settings
    if high is not None or low is not None:
        fz = st.fusion.model_copy(update={k: v for k, v in (("high", high), ("low", low)) if v is not None})
        st = st.model_copy(update={"fusion": fz})
    return _export(job, st)
