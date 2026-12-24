"""Standalone worker process.

Run with::

    python -m app.worker --loop        # production-ish
    python -m app.worker --once        # one job (tests/CI/demo)

The worker is a separate OS process from the API, which is what keeps the HTTP
request that starts a job fast: the API only inserts a row and returns 202.

``--loop`` runs two lanes in the one process.  Dataset exports (CPU and disk only,
seconds long) get their own thread, so an export never waits behind a GPU proposal
job that can run for an hour; every other kind runs on the main thread, still one
job at a time, which is what keeps a single job on the GPU.  Each lane is a full
:class:`JobWorker`: it claims atomically, heart-beats and fences its own job, and
stops on the shared stop event once its current job has finished.

When ``VLM_EMAIL_BACKEND`` is set, a third thread hands queued emails to the mail
server, so a slow or unreachable server never delays a job.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from datetime import datetime

from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from .adapters.registry import get_adapter
from .config import Settings, get_settings
from .db import SessionLocal
from .errors import ApiError
from .models import JobKind, ProcessingJob
from .services.mail import (
    EmailSender,
    deliver_pending_emails,
    describe_sender,
    get_sender,
    has_due_email,
)
from .services.media import FFmpegClipExtractor, FFmpegMediaProbe
from .services.pipeline import (
    claim_next_job,
    execute_job,
    fail_job_now,
    heartbeat,
    reap_stale_jobs,
    reconcile_search_state,
)
from .services.storage import LocalStorage
from .services.storage_gc import purge_storage

logger = logging.getLogger("vlm_annotate.worker")

# Kinds that never touch the model get their own lane in --loop; everything else
# (the GPU lane) runs one job at a time.  A new JobKind lands in the GPU lane
# unless it is listed here, which is the safe default for GPU memory.
CPU_LANE_KINDS: frozenset[JobKind] = frozenset({JobKind.dataset_export})
GPU_LANE_KINDS: frozenset[JobKind] = frozenset(JobKind) - CPU_LANE_KINDS

# Reaping, reconciling and the storage sweep are shared upkeep.  Each lane would
# otherwise repeat them on every poll, so only one lane runs them at a time; the
# other skips the tick instead of queueing behind it.  They stay safe next to a
# running job (reaper and repaint are conditional UPDATEs, the sweep is
# ownership- and age-gated), exactly as with a second worker process.
_upkeep_lock = threading.Lock()


class JobWorker:
    def __init__(
        self,
        settings: Settings,
        *,
        storage: LocalStorage | None = None,
        probe: FFmpegMediaProbe | None = None,
        extractor: FFmpegClipExtractor | None = None,
        kinds: frozenset[JobKind] | None = None,
    ) -> None:
        self.settings = settings
        self.kinds = kinds  # None = any kind (--once / --drain)
        self.storage = storage or LocalStorage(settings.storage_root)
        self.probe = probe or FFmpegMediaProbe(settings.ffmpeg_binary)
        self.extractor = extractor or FFmpegClipExtractor(settings.ffmpeg_binary)

    def run_once(self) -> bool:
        with SessionLocal() as session:
            if _upkeep_lock.acquire(blocking=False):
                try:
                    self._upkeep(session)
                finally:
                    _upkeep_lock.release()
            job = claim_next_job(session, kinds=self.kinds)
            if job is None:
                return False
            stop_beat = threading.Event()
            beat = threading.Thread(
                target=self._beat,
                args=(job.id, job.attempts, job.started_at, stop_beat),
                name=f"heartbeat-job-{job.id}",
                daemon=True,
            )
            beat.start()
            try:
                self._run_claimed(session, job)
            finally:
                stop_beat.set()
                beat.join()
            return True

    def _upkeep(self, session: Session) -> None:
        # Stale = 3 missed beats; a requeued job is then claimed like any other.
        reap_stale_jobs(session, 3 * self.settings.worker_heartbeat_seconds)
        # Repair any SearchVideo/Search row an older write path (or a hard
        # kill) left out of step with its job before picking up new work.
        reconcile_search_state(session, self.storage)
        # Drain storage cleanup a killed process left queued, and collect the
        # two directory kinds a late writer can repopulate after its row died.
        # Never fatal: a locked file must not stop job processing.
        try:
            purge_storage(
                session,
                self.storage,
                grace_seconds=self.settings.storage_gc_grace_seconds,
                batch_size=self.settings.storage_gc_batch_size,
            )
        except Exception:
            logger.warning("storage sweep failed", exc_info=True)
            session.rollback()

    def _run_claimed(self, session: Session, job: ProcessingJob) -> None:
        job_id, kind = job.id, job.kind
        adapter = None
        if kind == JobKind.candidate_proposal:
            try:
                adapter = get_adapter(job.adapter_name, self.settings)
            except ApiError as exc:
                fail_job_now(session, job, exc.code, exc.message)
                return
        execute_job(
            session,
            job_id,
            storage=self.storage,
            probe=self.probe,
            extractor=self.extractor,
            adapter=adapter,
            settings=self.settings,
        )
        try:
            status = job.status.value
        except ObjectDeletedError:
            # The job was deleted while it ran (its action or video was deleted).
            status = "deleted"
        logger.info("job %s (%s) finished with status=%s", job_id, kind.value, status)

    def _beat(self, job_id: int, attempts: int, started_at: datetime, stop: threading.Event) -> None:
        """Touch the job every interval so a long silent adapter step is not reaped."""
        while not stop.wait(self.settings.worker_heartbeat_seconds):
            try:
                with SessionLocal() as session:
                    if not heartbeat(session, job_id, attempts, started_at=started_at):
                        return  # lost ownership; the main thread learns at its next fence
            except Exception:
                # e.g. SQLite locked: harmless, only 3 missed beats in a row matter.
                logger.warning("heartbeat for job %s failed", job_id, exc_info=True)

    def run_forever(self, stop: threading.Event) -> None:
        lane = "any" if self.kinds is None else ",".join(sorted(k.value for k in self.kinds))
        logger.info(
            "worker lane %s started (poll=%ss)", lane, self.settings.worker_poll_interval_seconds
        )
        while not stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                logger.exception("worker iteration failed")
                worked = False
            if not worked:
                stop.wait(self.settings.worker_poll_interval_seconds)
        logger.info("worker lane %s stopped", lane)


class MailWorker:
    """Deliver the queued emails (invitations, password resets) to the mail server."""

    def __init__(self, settings: Settings, sender: EmailSender | None = None) -> None:
        self.settings = settings
        self.sender = sender if sender is not None else get_sender(settings)

    def run_once(self, stop: threading.Event | None = None) -> int:
        if self.sender is None:
            return 0
        with SessionLocal() as session:
            return deliver_pending_emails(session, self.sender, self.settings, stop=stop)

    def drain(self) -> None:
        if self.sender is None:
            return
        while True:
            self.run_once()
            # A whole batch can expire or fail while later messages are still due.
            with SessionLocal() as session:
                if not has_due_email(session):
                    return

    def run_forever(self, stop: threading.Event) -> None:
        if self.sender is None:
            return
        logger.info("mail lane started (%s)", describe_sender(self.sender))
        while not stop.is_set():
            try:
                self.run_once(stop)
            except Exception:
                logger.exception("mail delivery iteration failed")
            stop.wait(self.settings.worker_poll_interval_seconds)
        logger.info("mail lane stopped")


def run_lanes(settings: Settings, stop: threading.Event) -> None:
    """Run the CPU lane on a thread and the GPU lane on the caller's thread until ``stop``.

    If the GPU lane dies for any reason, ``stop`` is set so the CPU lane winds down
    too: a half-alive worker would keep claiming exports with nothing to supervise
    it.  The CPU lane is joined before returning, so no job is abandoned mid-run.
    """
    cpu_lane = threading.Thread(
        target=JobWorker(settings, kinds=CPU_LANE_KINDS).run_forever,
        args=(stop,),
        name="worker-cpu-lane",
    )
    mail_lane = threading.Thread(
        target=MailWorker(settings).run_forever, args=(stop,), name="worker-mail-lane"
    )
    cpu_lane.start()
    mail_lane.start()
    try:
        JobWorker(settings, kinds=GPU_LANE_KINDS).run_forever(stop)
    finally:
        stop.set()
        cpu_lane.join()
        mail_lane.join()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="VLM Annotate processing worker")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--loop", action="store_true", help="poll for jobs until stopped")
    group.add_argument("--once", action="store_true", help="process at most one job and exit")
    group.add_argument("--drain", action="store_true", help="process queued jobs then exit")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()

    if args.once:
        JobWorker(settings).run_once()
        MailWorker(settings).run_once()
        return 0
    if args.drain:
        worker = JobWorker(settings)
        while worker.run_once():
            pass
        # Due emails only: one waiting for its retry backoff stays queued for --loop.
        MailWorker(settings).drain()
        return 0

    stop = threading.Event()

    def _handle_signal(_signum: int, _frame: object) -> None:
        logger.info("stop signal received")
        stop.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    run_lanes(settings, stop)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
