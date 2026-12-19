# Implementation Log

Chronological record of what was actually built, changed and measured. Newest last.

## 2026-11-27 (latest) — A preflight adapter failure can no longer resurrect a canceled job

**Goal:** the fifth defect from PR review. The worker claims a job and only then resolves the model adapter
(`backend/app/worker.py::_run_claimed`). If that lookup fails, the worker calls `fail_job_now`, which painted
`failed` without checking that it still owned the job — so a cancel that landed in the claim-to-preflight window was
overwritten: the job went `canceled` → `failed` and the `SearchVideo` mirror carried the adapter message instead of
"Job canceled", un-settling the search the canceller had already settled.

**Code**

- `backend/app/services/pipeline.py` — `fail_job_now` now fences first, exactly like `execute_job` already did at the
  start of a run: `_fence(session, job)` and, on `JobInterrupted`, `session.rollback()` plus a debug log instead of
  writing the failure. The fence compares `(id, status='running', attempts)` atomically, so a canceled, reaped or
  re-claimed job keeps the state its new owner gave it. No new imports, no new status, no migration.

**Tests** — `backend/tests/test_searches.py::test_preflight_failure_does_not_resurrect_a_canceled_job`: one ready
video, claim the job, mark the search running, cancel through `POST /api/v1/jobs/{id}/cancel`, then hand
`fail_job_now` the `UNKNOWN_ADAPTER` error a preflight would report. The job stays `canceled`, the search stays
`failed` with `error_message == "Job canceled"`, and the video row keeps "Job canceled" rather than the adapter text.

**Verification:** written in a session where the shell executor is a no-op, so this was **not run here**. Expected:
`cd backend` then `..\.venv\Scripts\python.exe -m pytest -q` → **179 passed** (178 + 1), and
`..\.venv\Scripts\python.exe -m ruff check app tests` clean.

**Decisions / trade-offs:** `fail_job_now` is the only writer that runs before the job's first child write, so fencing
it closes the last pre-execution window without changing what a legitimately owned failure looks like. A fenced-out
preflight failure leaves the job in whatever terminal state the new owner set — `canceled` here — which is what the
cancel endpoint already promised the caller.

## 2026-11-27 (earlier) — Durable storage cleanup across the delete commit, and no orphan preview clips

**Goal:** the fourth defect from PR review. `DELETE /api/v1/videos/{id}` (and the project, action and export deletes)
committed the row changes and *then* unlinked the bytes, so a process that died in that window left the source file,
its clips and its `engine/` scratch directory on disk with no row left to name them — the reviewer reproduced it by
stopping at `settle_searches` and running another worker tick (3A). Separately, a preview clip extracted for a video
that was deleted while the extractor was paused was written afterwards and referenced by nothing (3B, reproducible on
`main` through the legacy workflow).

**Code**

- `backend/app/models.py` — new `PendingDeletion` (`pending_deletions`): `storage_key` String(512), `is_tree`,
  `reason`, `created_at`, `attempts`, `last_error`, index on `created_at`. No unique constraint on `storage_key`:
  duplicate intents are harmless and a unique would need a savepoint to survive the `IntegrityError`.
- `backend/alembic/versions/c4f7a1e9b2d5_pending_storage_deletions.py` — migration `0007`, `down_revision
  'b8d2e5a4c9f3'`, creates the table plus the index.
- `backend/app/services/storage_gc.py` (new) — `record_deletions` writes the intent rows **in the deleting
  transaction** (it does not commit), so "the row is gone" implies "the cleanup is still queued";
  `flush_pending_deletions` drains the queue (a key `path_for` rejects is dropped instead of retried forever, an
  `OSError` increments `attempts`/`last_error` and retries next tick); `purge_storage` drains the queue and sweeps the
  two places a late writer can create a key nobody references — `clips/` (against the live `candidates.clip_storage_key`
  set) and `engine/` (`job-*` kept while its job is `queued`/`running`, `features/video-*` kept while the video
  exists, because the next search reuses the cache). Ownership is checked before age: `VLM_STORAGE_GC_GRACE_SECONDS`
  (default 300 s) only gates a directory that is already unowned, so a momentarily unowned scratch dir mid-rename is
  not collected and a live extraction is never raced.
- `backend/app/api/videos.py`, `projects.py`, `exports.py` — the four delete endpoints queue their keys in the deleting
  transaction and flush them after the commit, instead of unlinking inline. `delete_action` keeps the feature cache
  (other searches on the video still use it).
- `backend/app/worker.py` — `run_once` runs `purge_storage(grace_seconds=..., batch_size=...)` next to
  `reap_stale_jobs`/`reconcile_search_state`, inside `try/except` + `rollback()`, so a locked file can never stop job
  processing.
- `backend/app/config.py` — `storage_gc_grace_seconds = 300.0`, `storage_gc_batch_size = 200`.
- `backend/app/services/pipeline.py` — the preview-clip loop in `_run_candidate_job` now fences **before** writing the
  clip (it used to extract first and fence at the bottom of the loop, which is exactly how 3B leaked), and re-checks
  that its candidate row still exists afterwards: if the video was deleted meanwhile it removes the file it just wrote
  and raises `JobInterrupted`.

**Tests** — `backend/tests/test_storage_gc.py` (9): a normal delete queues and drains; an interrupted delete (crash
after the commit) leaves the rows gone and the intents recoverable, and a later purge removes the files; a worker tick
drains intents from a dead process even with no job to claim; a late clip written after the delete is collected; the
grace period protects a fresh file and removes an old one; the engine sweep keeps a directory whose job is still live
and a feature cache whose video still exists, however old, while removing unowned ones; an unusable key is dropped; a
rolled-back delete queues nothing (otherwise the sweep would unlink a file a surviving row still points at); a failed
delete before the commit queues nothing and keeps the row and the file.

**Verification:** written in a session where the shell executor is a no-op, so these were **not run here**. Expected:
`cd backend` then `..\.venv\Scripts\python.exe -m pytest -q` → **178 passed** (169 + 9), and
`..\.venv\Scripts\python.exe -m ruff check app tests` clean. `alembic upgrade head` must be run once for
`c4f7a1e9b2d5` — the fixtures build their schema with `Base.metadata.create_all`, so a green suite does not exercise
the migration. (The suite is now 179 with the preflight regression test above.)

**Decisions / trade-offs:** ordered deletes (bytes first) were rejected because a crash there leaves rows pointing at
missing media, which is worse than a leak; a rename-to-trash scheme has the same crash window and still needs a sweep;
an append-only side log was rejected for concurrency and partial-line recovery. The residual gaps are accepted and
documented: a `.part` upload temp file in `videos/` is not covered by the sweep (uploads land under a final name with
`os.replace`, and a stale `.part` is inert), and a crash between the delete commit and `settle_searches` is still
repaired by `reconcile_search_state` rather than by the queue. Concurrent flushes are safe — the unlink is idempotent
and the first winner deletes the queue row.

## 2026-11-27 (later) — Reconciliation re-checks its observation, and settles stale terminal parents

**Goal:** two defects in `reconcile_search_state`, both reported from PR review with reproductions.

- **It could overwrite a newer result.** The sweep read a page of drifted rows and wrote them in one transaction, so a
  worker could finish one of those videos in between. The sweep then applied the observation it took before the pause:
  `SearchVideo` and the derived `Search` went from `done`/`done` back to `running`/`running`. Nothing repaired it,
  because both rows were then consistent with the stale job status the sweep had read.
- **It missed a stale terminal parent.** `retry_search` commits the replacement job and the `SearchVideo` row, then
  settles the aggregate. A kill in between leaves a `failed` `Search` whose only video is `queued` again — and the sweep
  only re-derived `queued`/`running`/`partial` parents, so it returned `0` and reported a torn database as clean.

**Code** (`app/services/pipeline.py`)

- New `_repair_drifted_search_video(session, *, row_id, row_status, job_id, job_status, wanted, message) -> bool`: the
  repaint is one conditional `UPDATE` that re-asserts **both** observations — `SearchVideo.id`, `SearchVideo.status` and
  `SearchVideo.job_id` as read, plus a scalar subquery requiring `ProcessingJob.status` to still be the status that
  justified the repair. It returns `rowcount == 1`; a mismatch means the world moved on.
- `reconcile_search_state` now captures scalars before writing, calls the helper, and on a miss does `session.expire_all()`
  and `continue` — so a skipped observation costs nothing and the next tick observes the newer state. The log line,
  `settled_searches.add(search_id)` and `repaired += 1` moved inside the applied branch, so a skipped write is not
  counted as a repair.
- New terminal-parent block: after the existing `still_busy` / `unfinished` pair, any `Search` in `done`/`failed` that
  still owns a `queued`/`running` video is added to `settled_searches` and therefore re-derived. The aggregate rules
  then move it to `queued`/`running`/`partial` as the videos dictate.
- Docstring updated to the four drift classes and to the accepted residual window.

**Tests** (`backend/tests/test_searches.py`, section 7, 3 new; 55 → 58 in the file, 166 → 169 in the suite)

- `test_reconcile_does_not_overwrite_a_newer_result` — monkeypatches `_repair_drifted_search_video` so a peer completes
  the very video the sweep is about to repaint; asserts the search stays `done` with `done_videos == 2` and that the
  next sweep finds nothing (`== 0`).
- `test_reconcile_settles_a_parent_left_failed_by_an_interrupted_retry` — job and row `queued`, parent `failed` with a
  stale `finished_at` and `error_message`; asserts `reconcile_search_state` repairs it (`>= 1`), the parent moves to
  `queued` with `queued_videos == 1`, `finished_at is None`, `error_message is None`, and that a second sweep is `0`.
- `test_reconcile_still_repairs_other_rows_after_a_skipped_observation` — two drifted rows, a peer completes the first
  during the sweep; asserts both rows end `done` and the search settles, i.e. one skipped observation does not abort the
  rest of the page.

**Verification:** implementation only in this session — the shell executor is a no-op here, so no test was run by the
agent. Run `cd backend`, then `..\\.venv\\Scripts\\python.exe -m pytest tests\\test_searches.py -q` (58 passed) and
`..\\.venv\\Scripts\\python.exe -m pytest -q` (169 passed), plus `..\\.venv\\Scripts\\python.exe -m ruff check app tests`.
No `alembic upgrade head` step is needed: no column, enum or constraint changed.

**Decisions:** repair with a conditional update instead of `SELECT ... FOR UPDATE` (SQLite ignores row locks, so a lock
would be untested by construction); treat a terminal parent with an in-flight video as drift for both `done` and
`failed`, because a `failed` search whose video was restarted is not a state any writer can produce.

**Open items / blockers:** an ABA on the job (`queued → running → queued` by the reaper between read and write) can slip
the guard; it self-heals on the next tick and cannot lose a newer finished result. The repaint is limited to the first
200 drifted rows per tick, as before.

## 2026-11-27 — Concurrent search restart leaves one replacement job

**Goal:** a search restart ran a read-then-write cycle with no guard: it read the failed `SearchVideo`, queued a
replacement job, then assigned `row.job_id = new_job.id`. Reported from PR review with a reproduction: two restart
requests released together both answered `202`, leaving **two queued jobs with only one linked to the
`SearchVideo`** — an orphan job that can never produce a result — and the replaced job could still be re-queued
through `POST /api/v1/jobs/{job_id}/retry`.

- The orphan was wasted work, not duplicate output: on claim, `_run_candidate_job` looks its `SearchVideo` up by
  `job_id`, finds none and raises `409 JOB_PRECONDITION_FAILED` before the adapter is called. The real damage was
  the retryable superseded job and the misleading `202`.
- `reconcile_search_state` cannot repair this: both the job row and the `SearchVideo` row look internally
  consistent, just no longer related to each other.

**Code**

- `app/api/searches.py` `retry_search`: the plain assignment became a compare-and-swap on the current link —
  `update(SearchVideo).where(id == row.id, job_id == row.job_id, status == 'failed')`
  `.values(job_id=new_job.id, status='queued', error_message=None)`. Exactly one concurrent request matches; the
  loser deletes the job it just queued (after checking nothing references it) and `continue`s.
- A restart in which **nothing** won is still `202` with the current search when the snapshot contained a failed
  video (the sibling request already restarted it) — the same tolerance `cancel_search` already had — and stays
  `409 SEARCH_NOT_RETRYABLE` when no video had failed, which is a real "nothing to restart".
- `app/services/pipeline.py` `retry_job`: a `candidate_proposal` job with `action_id IS NULL` is a search job, and
  it is only runnable while its `SearchVideo` still points at it. When the link is gone, `retry_job` now raises
  `409 JOB_SUPERSEDED` ("this job was replaced by a newer run of its search") instead of re-queueing a job that is
  guaranteed to fail its precondition. Project jobs (`action_id` set) and export jobs are untouched.
- **Rejected alternative:** a deterministic `Idempotency-Key` for the replacement
  (`search-retry:{search_video_id}:{old_job_id}`). It reads well, but two concurrent inserts of the same key collide
  on `uq_job_idempotency_key` at flush time and poison the caller's transaction, so the loser would have had to
  catch `IntegrityError` and retry anyway. The conditional update is one statement and needs no new failure mode.
- No migration: no column, enum or constraint changed. No new status either — the superseded job stays `failed`
  for history and nothing links to it.

**Tests** (`backend/tests/test_searches.py`, section 9, 4 new; 51 → 55 in the file, 162 → 166 in the suite)

- `test_concurrent_search_retry_queues_one_replacement_per_video` — simulates the peer request inside the endpoint
  call so both reach the swap with the same stale snapshot, then asserts exactly two job rows for the video (the
  original `failed` and exactly one `queued`), the `SearchVideo` pointing at the survivor, and `202` for the loser.
- `test_job_retry_refuses_a_superseded_search_job` — `POST /jobs/{id}/retry` on the replaced job → `409
  JOB_SUPERSEDED`, with no queued job created.
- `test_search_retry_after_a_lost_race_returns_the_restarted_search` — a request that loses the race answers `202`
  and reports the already-restarted search (`queued_videos == 1`, `failed_videos == 0`).
- `test_search_retry_still_refuses_when_no_video_failed` — pins the `409 SEARCH_NOT_RETRYABLE` branch so the new
  tolerance cannot swallow the genuine "nothing to restart" case.

**Verification:** implementation only in this session — the shell executor is a no-op here, so no test was run by
the agent. Run `cd backend`, then `..\.venv\Scripts\python.exe -m pytest tests\test_searches.py -q` (55 passed) and
`..\.venv\Scripts\python.exe -m pytest -q` (166 passed), plus `..\.venv\Scripts\python.exe -m ruff check app tests`.
No `alembic upgrade head` step is needed: this change adds no migration.

**Decisions:** tolerate a lost restart race with `202` rather than `409` (a duplicate click is not an error, and
`cancel_search` already behaves this way); refuse a superseded search job at `retry_job` rather than only at run
time; keep the old job `failed` instead of repainting it `canceled` so the history stays honest.

**Open items / blockers:** the loser still inserts and deletes a job row, which is harmless but shows up in
`processing_jobs` sequence gaps; the frontend must treat `409 JOB_SUPERSEDED` as "already restarted" rather than as
a hard error.

## 2026-11-26 — Idempotency request scope, and search-level cancel / restart

**Goal:** an `Idempotency-Key` replay was judged against mutable state instead of the request that created the
search. Reported from PR review with three reproductions:

- The same key with **different `params`** replayed the old search instead of returning `409` — `params` was never
  compared at all.
- Switching between an **explicit `video_ids` subset and the whole dataset** (either direction) also replayed,
  because the rule short-circuited "omitted `video_ids`" to a match.
- **Deleting a selected video** made an identical replay of the original explicit subset return `409`: the video
  scope was read from the live `search_videos` rows, which the delete removes.

Same review also asked for clear **cancel / restart semantics** on a search, as a frontend-cutover dependency.

**Code**

- `app/models.py` `Search.request_scope_json` (`Text`, NOT NULL, default `"{}"`): canonical JSON snapshot of the
  request — `dataset_id`, `prompt`, `params`, `adapter_name` (stored resolved, so omitting it equals naming the
  configured default) and the requested `video_ids` (`null` when the caller omitted them). Migration
  `b8d2e5a4c9f3_search_request_scope.py` adds the column with a `{}` server default so existing rows keep working,
  then drops the default.
- `app/api/searches.py`: `SCOPE_FIELDS` names the five fields that must match; `_request_scope` /
  `_dump_scope` (`sort_keys`, compact separators, so equal requests store equal text) / `_load_scope` /
  `_mismatched_fields` replace the old `_replay_matches`. `_replay_or_conflict` now raises
  `409 IDEMPOTENCY_KEY_REUSED` with `details.mismatched_fields`. Rows written before the column existed (`{}`) fall
  back to the old dataset + prompt comparison, with a logged warning.
- `create_search` builds the scope **before** resolving the adapter and the videos and stores it on the row, so a
  repeat still returns the original search after a video was deleted or an adapter was removed from the config.
- New `POST /api/v1/datasets/{dataset_id}/searches/{search_id}/cancel` (200) cancels every queued/running video via
  `cancel_job` and returns the settled search; a search that is already settled is returned unchanged, so the
  frontend can retry a cancel safely.
- New `POST /api/v1/datasets/{dataset_id}/searches/{search_id}/retry` (202) re-queues **only** the videos whose job
  failed, reusing `enqueue_candidate_job` with the failed job's adapter and params (falling back to the stored
  scope), and answers `409 SEARCH_NOT_RETRYABLE` when there is nothing to restart. Both endpoints require
  `dataset_admin` on a dataset the caller can access, and both keep exactly one writer per state.

**Matching contract**

| Field | Part of the match | Note |
|---|---|---|
| `dataset_id` | yes | a key is scoped to one dataset |
| `prompt` | yes | whitespace-stripped by the schema first |
| `params` | yes | exact canonical equality, no tolerance |
| `video_ids` | yes | compared as a set; `null` (= every ready video) is distinct from any subset |
| `adapter_name` | yes | stored resolved |
| `title` | no | presentation only |
| resolved video set | no | derived, and later uploads/deletes must not change the request identity |

**Tests:** `backend/tests/test_searches.py` section 9 — 16 tests: the reviewed local regression (create on one
video → delete it → replay the original request → same id, `total_videos` 0, `done`), params mismatch, subset→all
and all→subset, order/duplicate tolerance, title ignored, default adapter equivalence, adapter mismatch, a conflict
naming every mismatched field, the legacy `{}` fallback, search cancel across all videos, cancel idempotence, a
cancel that wins against a worker which already claimed the job, retry re-queueing only failures,
`SEARCH_NOT_RETRYABLE`, and the cancel/retry authorization matrix.

**No destructive change:** the column is additive and nullable-by-default at the SQL level for existing rows; no
table or column is dropped or renamed.

**Verification (actual):** `pytest -q` → **162 passed** and `ruff check --no-cache backend\app backend\tests` clean,
both run by the user on Windows on 2026-11-26. That matches the arithmetic: the suite holds 154 test functions over
15 files, two of them parametrised (6 and 4 cases), so `154 − 2 + 6 + 4 = 162` collected. Note that the suite does
**not** exercise migration `b8d2e5a4c9f3` — the fixtures build their schema with `Base.metadata.create_all` — so
applying it stays an explicit step:

```bash
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head    # c9f0d3a1b2e4 -> f1a4b8c2d6e9 -> b8d2e5a4c9f3
..\.venv\Scripts\python.exe -m pytest -q               # 162 passed
..\.venv\Scripts\python.exe -m ruff check app tests
```

## 2026-11-25 — Video deletion and its search settle in one transaction

**Goal:** `DELETE /api/v1/videos/{id}` could leave the database in a state no later run would repair. Reported from
PR review with two reproductions:

- A crash after `refresh_searches_for_video` returned but before the `Video` row was deleted left the video **and**
  its job in place while the search had already settled — with one video, `done` with zero videos. The settle
  committed (`_settle_search_status` commits by design so peers see the row), so the delete was no longer atomic with
  it.
- Deleting a video whose job was mid-run stranded the job. `Video.jobs` declared no `passive_deletes`, so SQLAlchemy
  loaded the children and **nulled** `processing_jobs.video_id` instead of letting the DDL cascade: the job survived
  with `video_id` *and* `project_id` NULL, the next candidate insert failed on its NOT NULL foreign keys, and the
  failed session then raised `PendingRollbackError` out of `execute_job`, leaving the job `running` for ever.

**Code**

- `app/services/pipeline.py`: `_settle_search_status(..., commit: bool = True)` and
  `refresh_searches_for_video(..., commit: bool = True)`. With `commit=False` the settle derives in place
  (`_recompute_search_status`) without committing or expiring, so a caller can own the whole transaction. New
  public `settle_searches(session, search_ids)` for the post-commit convergence pass, added to `__all__`.
- `app/api/videos.py` `delete_video`: `refresh_searches_for_video(..., commit=False)` → `session.delete(video)` →
  `session.commit()` → `settle_searches(...)` → storage cleanup. One transaction for the row removals, and the files
  are only touched after the commit, so a rolled-back delete never orphans a surviving row. The convergence pass
  runs afterwards on purpose: it must see a peer worker's committed row, which an in-transaction derivation cannot.
- `app/models.py` `Video.jobs`: `relationship(back_populates="video", passive_deletes=True)`, so the foreign-key
  cascade removes the jobs (and, through their own cascade, the candidates).
- `app/services/pipeline.py` `execute_job`: new `except SQLAlchemyError` branch placed before the generic handler.
  It captures `job_id`/`attempts`, rolls the poisoned session back, re-reads the row and returns quietly when the job
  is gone or was taken over; otherwise it fails the job through the normal path (`_record_failure` +
  `_commit_with_search_video`). A statement failure no longer escapes as `PendingRollbackError`.
- `app/access.py` `dataset_for_job`: docstring corrected — a delete now cascades instead of nulling, so the
  search-video/candidate fallbacks only cover rows left by older builds.

**Decision:** the job history of a deleted video goes with it. That is what the DDL (`ondelete="CASCADE"` on
`processing_jobs.video_id`) always intended, and the alternative — cancelling the jobs in the same transaction —
would keep `processing_jobs` rows whose video no longer exists, which is exactly the state that had no owner and no
dataset. The failing-job path above is what makes the cascade safe for a worker that is still running.

**No migration:** the fix is an ORM relationship option (the column and its `ON DELETE CASCADE` were already
migrated in `0001_initial_schema`) plus pure Python.

**Tests added** (section 8 of `backend/tests/test_searches.py`):

- `test_video_delete_rolls_back_with_its_search_settle` — monkeypatches `app.api.videos.refresh_searches_for_video`
  to run the real one with `commit=False` and then raise; after the session is gone the video, the job and the
  `SearchVideo` row are all still there and the search is not `done`; with the fault removed the same request
  succeeds and settles it.
- `test_deleting_a_video_mid_run_does_not_strand_the_job` — the adapter deletes its own video and then reports
  progress; `worker.run_once()` returns normally, no video/job/`SearchVideo`/`Candidate` row survives and the search
  is settled.
- `test_deleting_a_video_cascades_its_jobs_and_candidates` — after a successful run, deleting the video removes the
  job and its candidates and settles the search.
- `backend/tests/test_dataset_authz.py::test_job_whose_video_was_deleted_fails_closed` was rewritten: it used to
  reach the ownerless state by deleting the video, which now cascades. It builds the row with a raw
  `UPDATE ... video_id=None, project_id=None` instead, so the fail-closed rule is still pinned for rows an older
  build left behind.

**Verification (actual):** the suite was run on Windows after this change — **146 passed** — and held 138 test
functions at that point (three added in section 8 above, none removed; two of the 138 are parametrised, so
`138 − 2 + 6 + 4 = 146` collected). Later increments brought the suite to 162 — see the entry above. Run from
`backend/`: `python -m pytest -q` (146 passed at the time) and `python -m ruff check app tests`.

```bash
cd backend
..\.venv\Scripts\python.exe -m pytest -q          # 146 passed when this was written
..\.venv\Scripts\python.exe -m ruff check app tests
```

## 2026-11-25 — Job / SearchVideo / Search consistency across crashes and cancellation

**Goal:** the three levels could disagree, and each disagreement stranded a Search in a non-terminal state with
nothing left to finish it.

- A cancel or reclaim landing between `claim_next_job` and the start of `execute_job` was overwritten: the
  SearchVideo was painted `running` **before** any ownership check, so the row a cancel had just settled to
  `failed`/`"Job canceled"` was resurrected and the search hung in `running` forever.
- The job row and its SearchVideo mirror were committed in separate transactions everywhere except `cancel_job`:
  `_finish` and `_record_failure` committed the job alone, then the caller painted the row. A crash (or a
  `JobInterrupted` between them) left e.g. a `succeeded` job whose SearchVideo still said `running` — again a search
  that never finishes, and nothing recomputes it because no further event arrives.
- Rows written by older builds stayed wrong forever; nothing swept for drift.

**Code**

- `app/services/pipeline.py` `execute_job`: the first child write is now fenced. `_fence(session, job)` runs first,
  then the SearchVideo is set to `running` and committed, and only then is the aggregate settled; a `JobInterrupted`
  here rolls back, logs "no longer owned by this worker; not started" and returns the job untouched. A cancel that
  wins the race now stays won.
- `_finish` and `_record_failure` gained a keyword-only `commit: bool = True`; `execute_job` passes `commit=False`,
  paints the SearchVideo in the same transaction and commits once, then settles the search. The success,
  the three failure branches and the retry-requeue branch all follow that shape.
- New `_commit_with_search_video(session, job)`: commits the job's state and its SearchVideo mirror in **one**
  transaction, then derives the aggregate. `fail_job_now` and `retry_job` use it. The old
  `_sync_search_video_failure` helper is gone — its `commit()`-then-mirror shape was the bug.
- `_sync_search_video_status` is gone too: once every path inlined its repaint (`execute_job`,
  `reap_stale_jobs`, `cancel_job`) or used `_commit_with_search_video`, nothing called it. The module now has
  exactly one mirror writer per path, which is why `grep _sync_search_video` returns nothing.
- `reap_stale_jobs` and `cancel_job` now repaint the SearchVideo **inside** their existing transaction and settle the
  search only after the commit, so a peer session always sees the row before the aggregate is derived.
- New `reconcile_search_state(session) -> int` (exported): repaints any SearchVideo disagreeing with its job (the job
  is the source of truth; `canceled` maps to `failed` with `"Job canceled"`), and re-derives any Search still
  `queued`/`running`/`partial` whose videos have all settled. The drift predicate is computed in SQL, so an idle tick
  is one cheap query returning nothing. Idempotent: a second sweep returns 0. The return value counts **both** kinds
  of repair — repainted `SearchVideo` rows and `Search` aggregates that actually moved (`before` is read before the
  commit, then compared after `_settle_search_status`) — because a sweep that only settles a stale aggregate used to
  report 0, which reads as "consistent" to any caller that trusts the number.
- `app/worker.py` `run_once`: `reap_stale_jobs(...)` → `reconcile_search_state(session)` → `claim_next_job(...)`. It
  still returns `False` on an empty queue.
- **No migration:** pure Python; no column, table or enum changed (`canceled` deliberately stays out of the search
  enums — `SearchStatus`/`SearchVideoStatus` mirror `DESIGN_DESCRIPTION.md:121`, which names only
  `queued`/`running`/`done`/`failed`).
- `tests/test_searches.py`: new section 7 with `_search_with_two_videos` and four tests —
  `test_execute_job_does_not_resurrect_a_canceled_video`,
  `test_reconcile_repairs_a_video_left_running_by_a_crashed_job`,
  `test_reconcile_settles_a_search_whose_videos_all_finished` (the child rows are committed but the aggregate never
  derived — the window the reaper cannot see because no job is stale, and it asserts the sweep reports the repair),
  `test_reconcile_repairs_a_requeued_job_and_settles_an_idle_search` (also asserts a second sweep returns 0).

**Not done:** `reconcile_search_state` repairs the child row from the job, never the reverse, and does not touch
`ProcessingJob` rows; a job whose `SearchVideo` row was deleted outright is not recreated.

**Verification:** written in a session where the shell executor was a no-op, so the 143 above was arithmetic, not
an observed run: the suite held **135 test functions** at that point; four of them were added in section 7 above.
Two are parametrised (`test_storage.py::test_path_for_rejects_traversal` expands to 6 cases and
`test_worker.py::test_only_failed_jobs_are_retryable` to 4), so `135 − 2 + 6 + 4 = 143` collected was the
prediction. The first real run came after the next increment (three more functions in section 8) and reported
**146 passed**. The suite is now 162 — see the newest entry. Run from `backend/`: `python -m pytest -q` and
`python -m ruff check app tests`.

```bash
cd backend
..\.venv\Scripts\python.exe -m pytest -q          # 146 passed when this was written
..\.venv\Scripts\python.exe -m ruff check app tests
```

## 2026-11-25 — Dataset authorization on the shared legacy routes

**Goal:** a merge-blocker reported in PR review. The dataset routes created in Sprint 3 check membership and
role, but the routes inherited from the single-project API serve the very same rows **by primary key only**:
`GET/DELETE /videos/{id}`, `GET /videos/{id}/stream`, `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/retry`,
`POST /jobs/{id}/cancel`, `GET /jobs/{id}/candidates` and the whole `/candidates/{id}*` family never resolved a
principal. With `VLM_API_TOKEN` unset (the default in development) any caller could read, stream or delete a
dataset video, and read or cancel a dataset search job, by guessing an id. `VLM_AUTH_REQUIRED=true` did not close
the hole either, because those handlers never depended on an auth dependency at all.

**Code**

- `app/access.py` (new): ownership resolution plus the per-resource guards. `dataset_for_video` reads
  `video.dataset_id`; a job carries no dataset column, so `dataset_for_job` derives it from `job.video_id`, then
  from its `search_videos` row → `searches.dataset_id`, then from a candidate it produced (a `DELETE /videos/{id}`
  nulls `processing_jobs.video_id`, because `Video.jobs` has no `passive_deletes`); `dataset_for_candidate`
  prefers `candidate.search_id` and falls back to the video.
  `_require_membership_then_roles` answers `401` for an anonymous caller, then `404` for a non-member (the
  existence of a dataset must not leak, exactly like `_require_access` in `api/datasets.py`) and `403` for a
  member lacking the role. It runs **inside the handler**, after the row is loaded — binding `require_roles` as a
  route dependency cannot express that order, because dependencies run before the body and a stranger would get
  `403` instead of `404`. `filter_visible_jobs` handles the one list endpoint, which cannot 404 per item.
- `app/deps.py`: new `get_optional_principal`. The shared routes serve legacy project rows that were never
  authenticated, so a required dependency would `401` anonymous callers and break them once `VLM_AUTH_REQUIRED`
  is on. It validates a *presented* token (invalid/expired still `401`) and otherwise returns an anonymous
  principal, letting the per-row guard decide. With authentication switched off it returns the synthetic
  administrator, so development stays unauthenticated end to end.
- `app/api/videos.py`, `app/api/jobs.py`, `app/api/candidates.py`: every shared handler now takes the principal and
  calls the matching guard. `delete_video` authorizes **before** touching anything, so a refused delete leaves the
  row, the stored file and the engine artefacts in place. Writes that change a dataset need `dataset_admin`
  (`DATASET_WRITE_ROLES`); annotating needs only membership, because that is the annotator's job.
  `create_processing_job` now answers `409 PROJECT_MISMATCH` for a dataset video before looking the action up —
  actions belong to projects, and dataset work is launched through `POST /datasets/{id}/searches`.
- `app/api/candidates.py` `list_project_candidates` deliberately takes **no** principal: its query is pinned to
  `Video.project_id == project_id`, and a dataset video has `project_id IS NULL`, so dataset rows cannot appear.
- **No migration:** pure Python; no column, table or enum changed.
- `tests/test_dataset_authz.py` (new, 9 tests): the four-caller matrix (administrator, `dataset_admin` member,
  annotator member, signed-in **non-member who holds the global `dataset_admin` role** — the case the role checks
  alone would get wrong) plus anonymous, across reads and mutations; refusals are asserted to have no side effect
  (the row and the stored bytes survive a refused video delete, a refused cancel leaves the job status untouched,
  a refused annotation creates no row). One test drives the entire legacy project flow unauthenticated to pin that
  nothing changed there.

**Decision to note:** ownership is not always derivable. A search job whose video was deleted has `video_id IS
NULL` **and** `project_id IS NULL`, and the `search_videos` row is gone too, so no join can attribute it. It is
made visible to administrators only and `404` to everyone else — fail closed rather than fall back to "no check".

**Not done:** `annotation.reviewer` still comes from the request payload (`"anonymous"` when empty) instead of the
session identity; that is a separate, deliberate gap so the review UI keeps working for unauthenticated
development.

**Verification:** written in a session where the shell executor was a no-op, so the 134 above was arithmetic (the
prior 125 plus 9 in `test_dataset_authz.py`), not an observed run. Verified later: the suite reported **146 passed**
after the following increment, which includes these 9. The current count is 162 — see the newest entry. Run from
`backend/`: `python -m pytest -q` and `python -m ruff check app tests`.


## 2026-11-25 — Review-filter combination and concurrent search completion

**Goal:** two defects reported in PR review. (a) Filtering the candidate lists by `review_state` **and**
`verdict` together returned `500`: each condition added its own join of `annotations`, so the compiled SQL
selected the table twice and every column reference became ambiguous. (b) Two workers finishing the last two
videos of the same search at the same moment could leave that search `running` for ever: each derived the
aggregate from a transaction that did not include its peer's committed `SearchVideo` row, both wrote
`running`, and nothing derived the search again.

**Code**

- `app/api/searches.py` (`list_search_candidates`) and `app/api/candidates.py` (`list_project_candidates`):
  `annotations` is now joined **at most once**. `review_state=unreviewed` keeps the outer join
  (`Annotation.id IS NULL`); `reviewed` *or* a standalone `verdict` filter adds the single inner join; the
  verdict predicate is a plain `.where()` on that same alias. `review_state=unreviewed&verdict=…` is still an
  empty result, not an error.
- `app/services/pipeline.py`: new `_settle_search_status(session, search_id, *, max_rounds=3)` **commits the
  row write first and only then derives** the aggregate, re-deriving with `session.expire_all()` until the
  derived status stops changing. Whoever commits last therefore always reads the rows its peer already
  committed and settles on the terminal state.
- `app/services/pipeline.py`: `_sync_search_video_status` routes through `_settle_search_status` when
  `commit=True`; with `commit=False` (reaper, cancel — the caller owns the transaction and must keep the
  multi-row update atomic) it keeps deriving in that same transaction. `refresh_searches_for_video` settles
  each affected search, so a worker finishing another video of the same search is not missed.
- `tests/test_review_filters.py` (new, 3 tests): each filter alone, the previously failing combination on both
  the project and the search route, the `unreviewed + verdict` empty case, and verdict-only.
- `tests/test_searches.py`: `test_concurrent_completion_settles_the_search` spies on `_recompute_search_status`
  and, at each derivation, reads the rows from a **separate** session to assert the worker's own row is already
  committed and visible; it then finishes the second video and asserts the search reaches `done`.
- **No migration:** pure Python; no column, table or enum changed.

**Trade-off to note:** `refresh_searches_for_video` now commits internally, so in `DELETE /videos/{id}` the
`SearchVideo` rows are committed just before the `Video` row is deleted. If that final delete failed, the
affected searches would already have settled as though the video were gone. Accepted because the delete is a
single row with no blocking FK.

**Verification (actual):** `pytest -q` run by the user on Windows (2026-11-25) — **all tests pass**. The suite
is now **125 tests**: the prior 121, plus 3 in `test_review_filters.py` and 1 concurrency test in
`test_searches.py`.

## 2026-11-24/25 — Stuck Search statuses: cancel, requeue, retry and video deletion

**Goal:** a `Search` must never stay `queued`/`running` forever. Before this change, three paths broke the
`Search` ↔ `SearchVideo` invariant: `cancel_job` never touched the `SearchVideo` row it belonged to,
`reap_stale_jobs` re-queued or failed the job but left the row `running`, and deleting a video left
`SearchVideo` rows pointing at a row that no longer existed (the `videos` list kept a ghost entry and the
parent `Search` never settled). The same held for `retry_job`.

**Code**

- `app/services/pipeline.py`: new `_sync_search_video_status(session, job, status, error_message=None,
  *, commit=True)` is now the single choke point — it resolves the `SearchVideo` by `job_id`, writes
  status/message, and recomputes the parent. The old `_sync_search_video` was deleted; every caller
  (`execute_job`, `fail_job_now`, `cancel_job`, `reap_stale_jobs`, `retry_job`) goes through the new helper.
- `app/services/pipeline.py`: `_recompute_search_status` now settles an empty row set as `done` with
  `finished_at` instead of returning early (deleting the last video must not freeze the search), and it fills
  `Search.error_message` from the first failed video when the search is `failed` (clearing it otherwise).
- `app/services/pipeline.py`: new public `refresh_searches_for_video(session, video_id)` drops the
  `SearchVideo` rows of a video and re-derives each affected search; exported in `__all__`.
- `app/services/pipeline.py`: `reap_stale_jobs` and `cancel_job` paint the ORM `job` object in memory before
  syncing, because the preceding bulk `update()` uses `synchronize_session=False` and `expire_on_commit=False`
  would otherwise make the helper read a stale status and take the wrong branch.
- `app/api/videos.py`: `delete_video` calls `refresh_searches_for_video` **before** `session.delete(video)`.
- **No migration:** the fix is pure Python. A canceled job is represented as `SearchVideoStatus.failed` with
  `error_message = "Job canceled"` — adding a `canceled` member to the search enums was rejected because it
  contradicts the documented state machine (`DESIGN_DESCRIPTION.md:121`) and would need model, schema, API and
  SQLite constraint work for no behavioural gain.
- `tests/test_searches.py`: 7 new regression tests (section 6), each starting from the state a worker leaves
  mid-run rather than from `queued`, so they fail against the old code: cancel one video → `running` with
  `failed_videos == 1` and `"Job canceled"` kept; cancel all → `failed` with the reason on the search; reaper
  requeue → `SearchVideo` back to `queued` and the job claimable again; reaper exhausted → `failed` with
  `"attempts exhausted"`; retry → `SearchVideo` and search back to `queued` with the error cleared; delete a
  running video → search re-derived and no orphan row; delete the last video → `done` instead of stuck.

**Verification (actual):** `pytest -q` → **121 passed** (2026-11-25; 7 new tests on top of the prior 114) and
`ruff check --no-cache backend\app backend\tests` clean, both run by the user on Windows.

## 2026-11-24 — Dataset search listing + `Idempotency-Key` on search creation

**Goal:** give the frontend a way to restore the search list on page reload (`GET /datasets/{id}/searches`)
and make search creation replay-safe so a double click cannot fan out a second search.

**Code**

- `app/models.py`: `Search.idempotency_key` (`String(100)`, nullable) + `UniqueConstraint` named
  `uq_search_idempotency_key`. The key lives on the **search**, not on the per-video jobs: the search is the
  unit of de-duplication, and reusing suffixed job keys would create a second `Search` whose `SearchVideo` rows
  point at already-finished jobs and would stay `queued` forever.
- Migration `f1a4b8c2d6e9_search_idempotency_key.py` (down_revision `c9f0d3a1b2e4`): batch
  `add_column` + `create_unique_constraint`; `downgrade()` reverses both.
- `app/api/searches.py`:
  - new `GET /datasets/{dataset_id}/searches` → `list[SearchOut]`; `get_current_principal` + `_require_access`
    (admin sees all, member sees own datasets, non-member gets `404 DATASET_NOT_FOUND`); filters `status`
    (alias for the `SearchStatus` enum), `limit` (default 100, 1…500) and `offset` (default 0); newest first
    (`created_at desc, id desc`). Counts come from a single `_aggregate_many` query (`SearchVideo.search_id IN
    (...)`) so the list does not issue one query per row.
  - `create_search` now accepts an optional `Idempotency-Key` header (≤100 chars). Lookup by key before
    creating; a replay returns `202` with the existing search and its **current** aggregated state. A replay
    with a different `prompt`/`dataset_id`/`video_ids` scope raises `409 IDEMPOTENCY_KEY_REUSED`. The
    `flush()` is wrapped in `try/except IntegrityError` → rollback + re-select + replay, so two concurrent
    requests with the same key cannot both create a search. A blank header is normalised to `None`.
  - helpers `_aggregate_many`, `_with_counts`, `_detail`, `_video_ids_for`, `_replay_matches`,
    `_replay_or_conflict`; `_aggregate` kept as a thin wrapper.
- `tests/test_searches.py`: 10 new tests (20 total) — listing scoping/counts/paging/`status` filter/empty
  dataset/unknown dataset/membership, and idempotency replay, distinct keys, payload conflict, >100-char key
  (`422`), replay-after-worker-run, and replay when `video_ids` was originally omitted.

**Verification:** `alembic upgrade head`, `pytest` and `ruff` were not runnable in the session that wrote this
entry (the shell executor was a no-op there). The suite was later confirmed green on Windows at **121 passed** once
the 2026-11-25 lifecycle tests were added; this increment accounted for 114. The current count is 162 — see the
newest entry.
Run from `backend/`: `..\.venv\Scripts\python.exe -m alembic upgrade head`, then
`..\.venv\Scripts\python.exe -m pytest -q`, then `..\.venv\Scripts\python.exe -m ruff check app tests`.

## 2026-11-20/21 — Search & SearchVideo: models, migration, fan-out, worker sync, dataset videos, tests

**Goal:** implement the Sprint 3 Search layer (S3-06): one free-text prompt over all ready videos of a dataset,
fan-out to per-video jobs, worker status synchronisation, aggregate search status, and dataset-scoped video
upload/listing — without breaking the legacy project/action/job path.

**Code**

- `app/models.py`: `Search` + `SearchVideo` tables; `SearchStatus` (`queued|running|done|partial|failed`) and
  `SearchVideoStatus` (`queued|running|done|failed`) enums; `Video.dataset_id` and `Candidate.search_id` (nullable
  FK) added; `Video.project_id` and `ProcessingJob.project_id` relaxed to nullable for dataset-only searches.
- `app/schemas.py`: `SearchCreate`, `SearchOut`, `SearchDetailOut`, `SearchVideoOut`; `VideoOut.project_id` and
  `JobOut.project_id` made optional; `CandidateOut.search_id` added.
- `app/api/searches.py` (new): `POST /datasets/{id}/searches` (fan-out, 202), `GET /searches/{id}` (aggregated
  status + counts + per-video list), `GET /searches/{id}/candidates` (review-state/verdict filters).
- `app/api/datasets.py`: `POST/GET /datasets/{id}/videos` (upload via the shared `ingest_video` helper, list).
- `app/api/videos.py`: upload logic extracted into `ingest_video(file, *, subdir, project_id, dataset_id, ...)`;
  `upload_video` is now a thin project wrapper.
- `app/services/pipeline.py`: `enqueue_candidate_job` accepts `action=None`; `_run_candidate_job` sources the
  prompt from `Search` via `SearchVideo` when there is no action and stamps `Candidate.search_id`; worker syncs
  `SearchVideo` status and recomputes parent `Search.status`/`finished_at` on start/success/failure.
- Migrations: `e5b9c3d7a2f1_search_and_search_video.py` (searches + search_videos + video/candidate nullable FK
  columns) and `c9f0d3a1b2e4_nullable_processing_job_project.py` (processing_jobs.project_id nullable).
- `tests/test_searches.py` (new, 9 tests): fan-out skips non-ready videos and stamps `search_id`; requested-video
  filtering + auto title; out-of-dataset video rejection; zero-ready-videos → `done`; status aggregation
  transitions; partial (one fails) and failed (all fail) searches; role + dataset scoping.

**Verification (actual):** `pytest -q` → **103 passed** (2026-11-21; 9 new search tests on top of the prior 94).
Run from `backend/`: `..\.venv\Scripts\python.exe -m alembic upgrade head` then
`..\.venv\Scripts\python.exe -m pytest -q`.

**Not done yet:** re-running existing searches on newly added videos (v1.2 SearchVideo behaviour); dataset-scoped
exports; `DELETE /datasets/{id}/members/{user_id}`. (Search `Idempotency-Key` was added later — see the
2026-11-24 entry.)

## 2026-11-19 — Sprint 3: session auth, invitations and datasets

**PR:** #48 (`feat/auth-datasets`) · **Goal:** implement the first Sprint 3 increment (S3-01…S3-05) without
breaking the existing demo.

**Code**

- `app/security.py`: PBKDF2-HMAC-SHA256 password hashing (260k iterations, per-user salt) and hashed session
  tokens; constant-time verification.
- `app/models.py`: `User`, `Invitation`, `UserSession`, `Dataset`, `DatasetMembership`; global `UserRole`.
- `app/api/auth.py`: bootstrap, login, logout, me, single-use invitations, accept-invitation, user list;
  account lockout after failed attempts.
- `app/api/datasets.py`: dataset CRUD, membership listing/assignment, admin vs dataset-admin scoping.
- `app/deps.py`: `Principal`, session validation, `require_roles`; `VLM_AUTH_REQUIRED` opt-in (default `false`).
- Migration `d03f1c4ffd30_auth_and_datasets.py`; verified with `alembic upgrade head` and `alembic check` on a
  fresh SQLite file, then exercised the API with `create_all` disabled.

**Verification (actual)**

```text
pytest -q                     90 passed (10 new auth/dataset tests)
ruff check app tests          clean
alembic check                 no new upgrade operations
migrated-schema API check     bootstrap 201, login 200, me 200, dataset 201, list 200
```

**Not done yet:** login/invitation UI; refresh tokens and password reset; moving project/video/job routes to
session auth and signed media URLs (R-18); video-to-dataset migration; email transport for invitations.

## 2026-11-15 — Sprint 2 closeout

**Goal:** close Sprint 2 with verified evidence, review/retrospective slides and the Status deck due 16 Nov.

**Verification run (actual)**

```text
pytest -q                     56 passed
ruff check app tests          All checks passed
scripts/smoke_e2e.py          26/26 checks -> docs/evidence/smoke-e2e-20261115-180704.json
npm run build                 PASS (285.93 kB JS / 18.34 kB CSS)
npm test                      21 passed
```

**Artifacts produced**

- `presentations/sprint-02-review.pptx` (11 slides) + Markdown source
- `presentations/sprint-02-retrospective.pptx` (8 slides) + Markdown source
- `presentations/03-status.pptx` (12 slides) + Markdown source
- `docs/sprint-reviews/sprint-02.md`, `docs/retrospectives/sprint-02.md`
- `docs/weekly-reports/week-03.md` (final)
- Sprint backlog closed (77/82 done, 2 blocked, 3 carried over); burndown finalised at 5 SP remaining
- Deliverables register, presentations README and test plan updated

**Not done / unverified**

- No evidence recorded for the 10 Nov presentation or the 13 Nov document submission (team must confirm).
- No client answers from the 13 Nov meeting exist in the repository.
- Real 10–30 min video validation carried to Sprint 3.
- No application code changed in this session.

## 2026-11-12 — Requirements/design alignment with customer answers (documentation only)

**Inputs:** Requirements Definition v1.1, Design Description v1.1 and the Datasets memo (archived in
`docs/inputs/2026-11-12/`), plus the customer emails (CE-1, CE-2) and supervisor emails.
**No application code was changed in this session.**

**Key changes absorbed**

- Dataset Administrators may **invite users**; roles are **global**; accounts are **email-only** (CE-2).
- The MVP loop is `sign-in → dataset → prompt → detection → review → JSON export`; summaries/tags are outside it.
- A **Gemini API key** was supplied (free tier); privacy approval for face-containing videos is the blocker.
- **12 GB VRAM laptops** are offered by the university; 7–8 B bf16 does not fit; API or 4 B quantised is the path.

**Documents updated**

- `docs/REQUIREMENTS.md` → v1.2: 27 FR (DS/PR/DET/REV/EXP/SRCH/USR), 14 NFR, ENG-1…13, KPIs, implementation
  status per requirement, open questions trimmed to the unresolved ones.
- `docs/DESIGN_DESCRIPTION.md` → v1.2: target architecture, data model, auth/roles, search flow, detection
  engine, OpenLABEL JSON proposal, honest implementation status.
- `docs/ARCHITECTURE.md`, `docs/API_CONTRACTS.md`, `docs/DATABASE_SCHEMA.md`: target v1.2 + current slice.
- `docs/MODEL_EVALUATION.md`: Gemini, VideoJev-4B, test datasets and licences.
- `docs/RISK_REGISTER.md`: R-19…R-26 (scope pivot, privacy approval, key/quota, timeline, VRAM, licences,
  schema, quality).
- `docs/PRODUCT_BACKLOG.md`: epics E10–E13 and PB-43…PB-69.
- `docs/customer/CUSTOMER_DECISIONS.md`: transcription of the emails (no secrets).
- `docs/CLIENT_MEETING_BRIEF_2026-11-13.md` + generated DOCX/PDF for the client meeting.
- `docs/course/DSD_DELIVERABLES_REGISTER.md`, `docs/weekly-reports/week-03.md`, `docs/SPRINT_BACKLOG.md`.

**Verification**

- Markdown link check: 0 missing links across the docs tree.
- DOCX reopened and PDF exported (LibreOffice Kit); 6 pages rendered and visually checked.
- No tests were re-run because no code changed; the last green state remains 56 backend + 21 UI tests.

**Open at the end of the session**

- Requirements/Design v1 submission due **2026-11-13 23:59**; the team's PDFs must be regenerated/reconciled.
- Gemini key redemption status unknown; the one-time link may have expired.
- The customer's OpenLABEL example is still missing from the repository.

## 2026-11-05 — Bootstrap and Sprint 2 vertical slice

**Starting state:** the working directory contained only the prompt pack and a 45-line calendar/register
Markdown file. **No Git repository, no application code, no docs tree.** Week 1 deliverables (Project Plan v1
deck, due 2026-11-02) did not exist. This is recorded as a missed deadline, not backdated.

### Environment

| Item | Value |
|---|---|
| OS | Windows 11 |
| Python | 3.14.4 (`.venv` at repo root) |
| Node / npm | 24.22.1 / bundled |
| GPU | RTX 4060 Laptop, 8 GB (no model weights installed) |
| ffmpeg | bundled by `imageio-ffmpeg==0.8.1` |

### Work performed

1. `git init -b main`; `.gitignore` for Python, Node, `data/`, `.env`.
2. Created `backend/` package: config, DB session, SQLAlchemy model (7 tables), Pydantic schemas, validation,
   error envelope, storage, media (ffmpeg probe/clip), adapters (mock + Qwen stub + registry), pipeline
   (enqueue/claim/execute/retry/export), worker CLI, API routers, app factory.
3. Alembic initialised; `0001_initial_schema.py` autogenerated, corrected (custom `UTCDateTime` → `sa.DateTime`
   for DDL), applied to a fresh SQLite database; table set compared with `Base.metadata` → **match**.
4. Wrote 56 pytest tests across validation, storage, projects, videos, flow, worker, security.
5. Wrote `scripts/smoke_e2e.py` (real ffmpeg, real HTTP client, real worker) and generated
   `docs/evidence/smoke-e2e-20261105-170733.json`.
6. Wrote the course artifact set and the design/requirements documentation (see file list in the weekly
   report).
7. Built presentation source and PPTX decks (Project Plan v1, Sprint 1 review, Sprint 1 retrospective,
   Requirements & Design v1) from one content model (`presentations/deckbuild.py`), rendered and visually
   inspected the Requirements & Design cover and table slides with LibreOffice.
8. Built the React UI in `frontend/` (separate workstream) and verified it independently:
   `npm run build` → 41 modules, 285.93 kB JS / 18.34 kB CSS (gzip 86.49 / 4.44), 0 TypeScript errors, and
   `npm test` → 21 tests passing. The UI workstream also ran a **headless Chrome end-to-end pass** against
   the real API/worker (upload, mock job, review, clip playback, export, 375 px layout); its screenshots were
   not retained, so that result is reported rather than independently reproducible (PB-42).
   `GET /` served by FastAPI returns the SPA (200, `text/html`).
9. Started the real server (`uvicorn` on :8010) and probed it with HTTP: `/api/v1/health` → `ok`,
   `/` → 200 HTML, `/api/v1/projects` → `[]`, `/api/docs` → 200.
10. Recorded a limitation found by the UI workstream: `<video src>` cannot send a bearer header, so a
   token-protected deployment breaks playback (R-18, PB-41). Documented in API contracts, install and user
   manuals; token stays off for demos.

### Defects found and fixed during the session (kept for honesty)

| Symptom | Root cause | Fix |
|---|---|---|
| Bearer token not enforced (`/projects` returned 200 without a token) | FastAPI 0.162 / Starlette 1.10 lazy `_IncludedRouter` inclusion dropped the parent router's `dependencies` | Replaced router-level guard with HTTP middleware (secure-by-default) + kept the dependency |
| 500 `TypeError: Object of type ValueError is not JSON serializable` on a blank project name | Pydantic v2 validation `ctx.error` contains an exception object | Error handler now sanitises `ctx` values to primitives |
| Job never retried after a generic adapter failure | Base `AdapterError.retryable = False` by default | Base class now retryable; `AdapterUnavailable` overrides to non-retryable |
| Migration failed with `NameError: app` | Autogenerate emitted `app.models.UTCDateTime` without an import | Migration uses `sa.DateTime(timezone=True)` (DDL-equivalent) |
| `StorageError` module written to `services/__init__.py` by mistake | Mis-targeted write | Moved to `services/storage.py`, package init restored |
| Ruff: 85 findings (B008, StrEnum, imports, etc.) | First-pass code | `ruff --fix`, enums → `StrEnum`, B008 ignored for FastAPI idiom, 3 manual fixes |

### Commands and results

```text
.\.venv\Scripts\python.exe -m pytest -q
56 passed, 1 warning in 5.12s

.\.venv\Scripts\python.exe -m ruff check app tests
All checks passed!

alembic upgrade head (fresh SQLite)  → 7 tables, MATCH with metadata

.\.venv\Scripts\python.exe scripts\smoke_e2e.py
checks: 26/26 passed

cd frontend; npm run build
tsc --noEmit + vite build OK (41 modules, 285.93 kB JS / 18.34 kB CSS)

cd frontend; npm test
2 files, 21 tests passed

uvicorn app.main:app --port 8010  (live)
health ok · / 200 text/html · /api/v1/projects 200 [] · /api/docs 200
```

### Notes / open items

- **No commit was created.** Repository initialised only; committing is left to the team's policy
  (`docs/TEAM_WORKING_AGREEMENTS.md`). `git status` therefore shows every file as new.
- **No upload to the course page** was performed or is claimed.
- `data/` is empty after the session except the ignored default database created by the app factory.
- The frontend workstream was stopped after its build and tests were verified; it did not return a written
  report, so the UI numbers above are the harness's own measured output, not a self-report.
- Deck PPTX files were re-opened with python-pptx (slide counts 16 / 20 / 9 / 8) and spot-rendered; tables
  were tightened after the first render showed an over-tall header row.

## 2026-11-16 — VideoJev-4B engine integrated as the `videojev` adapter

**Goal:** replace the mock-only detector path with the self-hosted zero-shot grounding engine.

**Changed:** `video_grounding/` (library + debug/eval CLI, no HTTP server), `backend/app/adapters/videojev.py`,
`backend/app/services/pipeline.py` (exhaustive adapters), `backend/app/worker.py` (heartbeat lease, cancel),
batch endpoint `POST /projects/{id}/actions/{action_id}/jobs`, `scripts/smoke_videojev.py`;
`fusion.min_event_score` default lowered from 0.9 to 0.5; docs brought in line with this state.

**Results (actual):** Charades-STA, 300 videos / 822 queries, RTX 3070 Laptop 8 GB, `min_event_score` 0.9, before
verify: recall 0.690, precision 0.768, R1@0.5 0.460, mIoU 0.437. Rerun at the new default 0.5: recall 0.771,
precision 0.737, R1@0.5 0.507, mIoU 0.486, queries with no event 12.3% → 1.1%, scan + refine 0.66× the video
duration. All three SPEC targets missed (`video_grounding/docs/EVALUATION.md`).
*Note 2026-11-16 (later): Charades-STA is in-domain for VideoJev, so these numbers are reference only and
`min_event_score` 0.5 is provisional. Main accuracy benchmarks are now held-out sets: first the small
composites (2026-11-17 entry), then the long-video benchmark (`video_grounding/scripts/heldout_bench.py`,
2026-11-22 entry), which is the current KPI source.*

**Decisions:** [ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md) (VideoJev-4B is the first
real detector; supersedes the ADR-0004 Alpha target), ADR-0001 amendment (heartbeat lease). Gemini verify exists in
the engine but is off in the adapter. `mock` stays the default adapter.

**Open items:** real-model smoke (`scripts/smoke_videojev.py`) on the RTX 3070 laptop; product-footage validation
(10-30 min videos); peak VRAM at current sampling not recorded; test counts in docs not re-run at this commit.

## 2026-11-17 — Held-out composite benchmark results (VideoJev-4B)

**Goal:** check the SPEC targets on data VideoJev was not trained on (PB-70, S3-17).

**Commands run:** `video_grounding/scripts/composite_bench.py` on `youcook2_a`, `youcook2_b`, `bddx`; RTX 3070
Laptop 8 GB, `configs/rtx3070.yaml`, current defaults (`min_event_score` 0.5), found = IoU ≥ 0.3.

**Results (actual, before verify, which is what the product runs):**

| Benchmark | GT | Recall | Precision | CCR | Events per prompt |
|---|---|---|---|---|---|
| `bddx` (driving) | 72 | 0.472 | 0.228 | 0.941 | 21.3 |
| `youcook2_a` (cooking) | 12 | 1.000 | 0.048 | 0.833 | 20.8 |
| `youcook2_b` (cooking) | 12 | 0.750 | 0.044 | 0.778 | 17.2 |

Pooled recall 0.573 (55/96); cooking only 0.875 (21/24). Targets (recall ≥ 0.85, CCR ≥ 0.85) are **not met**
overall: recall only on `youcook2_a`, CCR only on `bddx`. Driving is the weak domain (lane change 2/10, stop for
lead vehicle 0/10); cooking finds the steps but floods the reviewer with false candidates. Optional Gemini verify
keeps every true cooking event and cuts events per prompt by about 85% (to about 3), but on driving it loses 9/34
true events, so it stays off in the product. Scan and refinement together took about 6× the video duration for the 18-prompt batch. A parallel experiment
shared the laptop. Details:
`video_grounding/docs/EVALUATION.md`.

**Open items:** driving recall and cooking precision (PB-71); `min_event_score` 0.5 still provisional, not re-tuned
on the composites (PB-72); product-footage validation.
*Note 2026-11-22: superseded by the long-video benchmark below; these composites had 24 and 72 GT events (recall
CI about ±0.13).*

## 2026-11-20 — Sprint 3 Alpha search resilience

**Base** `a1b8279` · Branch `feat/ui-auth` · DET-3, DS-3, PR-1.

- The dataset and search status views schedule a refresh after the preceding load settles. They stop
  on a terminal state or a 401. A 401 in a signed-in session returns the UI to sign-in.
- If a prompt is saved and the batch enqueue result is unknown or unsuccessful, the form keeps the
  saved action and reuses its enqueue key on retry. The saved search is also available by URL.
  Recovery with the original key applies while the form stays open. The current API saves the action
  and enqueues its jobs in separate calls.

| Check | Result |
| --- | --- |
| `cd frontend && npm run build && npm test` | Build passed. 42 tests passed, including 7 new regressions. |
| `./.venv/bin/python -m pytest -p no:cacheprovider backend -q` | 93 passed. One existing macOS failure in `test_path_for_rejects_traversal` for the backslash case, also reported in PR #42. |
| `./.venv/bin/ruff check --no-cache backend/app backend/tests` | Passed. |
| `./.venv/bin/python scripts/smoke_e2e.py` | 26/26 API and worker checks passed with FFmpeg and the mock detector. |
| Chrome 157, headless, API and worker on local SQLite | Alpha flow passed using the production UI build, auth OFF, an empty static token, a generated 720p MP4, and the mock detector. Verified dataset creation, upload, queued search, results, full-video seek and playback, review, navigation and reload. The JSON download included the accepted interval with its corrected timestamp. |

To repeat the browser check, follow [Plan A](DEMO_RUNBOOK.md#2-plan-a--live-path-68-minutes) with a fresh
demo database. Keep the worker stopped until the queued search survives a reload, then start it against
the same database. For the fault checks, intercept only these requests in a local browser test:

1. Forward the initial batch enqueue to FastAPI, confirm the upstream `202`, then drop its response.
   On the original build the next submit sent another create-action request and got `409`. The fixed
   build sends one create-action request in total, reuses the batch URL and `Idempotency-Key` and leaves
   one job for the fixture video. Two form submits in the same tick also leave one saved action.
2. While the search is queued, delay one `GET /api/v1/jobs` refresh for 3.4 seconds. The original build
   started the next refresh before that request finished. The fixed build waits for it to settle.
3. In a separate signed-in browser context on the queued search, return a test-only `401 INVALID_SESSION`
   from the jobs refresh. The original build kept polling. The fixed build returned to sign-in after one
   401 and made no further polls.

These checks used Chrome on macOS and Node 22.23.2. Firefox, Edge and VideoJev inference were outside
this run. Project/job session enforcement, Dataset membership for the workflow and protected playback
remain backend dependencies. The browser 401 was injected because the current jobs route still uses
the legacy static-token guard.

## 2026-11-22 — Held-out long-video benchmark results (VideoJev-4B)

**Goal:** replace the small composites as the KPI source (PB-70). The user judged them too small to be reliable:
24 cooking and 72 driving GT events, recall CIs of about ±0.13. Switched 2026-11-20.

**Commands run:** `video_grounding/scripts/heldout_bench.py` `select`, `prep`, `score`. One scan job per video, no
concatenation. YouCook2 validation split: 33 videos, 3.65 h, 300 steps, 29 recipes; prompts are the video's own steps
plus 3 absent steps from other recipes (12.1 per video). ROAD (ego-action labels at 12 fps): 20 videos, 2.75 h, 238
events; prompts are the six ego actions plus the absent prompt "the ego vehicle collides with another vehicle".
Videos are 5 to 30 min. RTX 3070 Laptop 8 GB with about 3 GB offloaded, `configs/rtx3070.yaml`, Gemini verify off,
engine defaults (coarse 1 fps / 32 frames, refine 2 fps / 64 frames, `min_event_score` 0.5). Run 2026-11-20 10:40 to
2026-11-22 01:31, 0 failed units. Selections: `video_grounding/benchmarks/heldout_youcook2.json`, `heldout_road.json`.

**Results (actual, 95% bootstrap CI over videos):**

| | YouCook2 | ROAD |
|---|---|---|
| Recall | 0.86 [0.81, 0.90] (258/300) | 0.47 [0.39, 0.56] (112/238) |
| CCR | 0.78 [0.70, 0.85] | 0.82 [0.72, 0.91] |
| Mean boundary adjustment | 4.2 s [3.5, 5.0] | 7.9 s [5.6, 11.1] |
| Candidates per present / absent prompt | 5.9 / 3.5 | 9.2 / 8.4 |
| Total time ÷ video length (all prompts in one job) | 5.72 | 4.71 |

ROAD recall by prompt: turn right 42/48, turn left 32/54, stop 35/100, overtake 3/12, move left 0/12, move right
0/12. Targets (recall ≥ 0.85, CCR ≥ 0.85): cooking recall 0.86 meets it as a point estimate but the lower bound is
0.81, so it is not confirmed; cooking CCR 0.78 misses. Driving misses widely: turns are found, lateral moves
(0/24), overtakes and most stops are not, and absent prompts give almost as many candidates as present ones, so the
model barely tells present from absent on driving. On cooking, absent prompts give fewer candidates than present
ones. The composite results (cooking 0.875, driving 0.47) agree in direction and are superseded. These timings measure multi-prompt benchmark jobs. The separate [single-prompt measurements](../video_grounding/docs/EVALUATION.md#speed-kpis)
report the elapsed job time for each video and prompt.

**Open items:** driving recall and absent-prompt false candidates (PB-71); `min_event_score` sweep (PB-72);
product-footage validation.

## 2026-11-25 — Phase 3A: frontend session hardening

**Base** `a3fa00c` (includes PR #52) · Local branch `feat/ui-auth-session` · USR-1, USR-2,
USR-5, NFR-12, NFR-13.

On the baseline, a network error, 403 or 5xx could open Development mode during bootstrap. A
malformed 200 could also mount protected UI. The frontend now grants anonymous access after a
validated HTTP 200 from the real Dataset list. Without credentials, a 401 shows sign-in. A stored
bearer token is verified with `GET /api/v1/auth/me`; a 401 clears it and requires sign-in. Other
failures gate the workspace and let the user retry.

One session check at a time runs at 30-second intervals after completion. On a failed check, the
workspace closes until the server confirms the retained token. A successful check refreshes the
role. Storage changes from other tabs invalidate earlier work, and cancelled or superseded responses
cannot reopen the workspace. A closed workspace cancels its fetches, uploads and scheduled
refreshes. Logout attempts server revocation with the previous bearer token and reports if that
could not be confirmed. Sign-in resumes protected hash routes and unsaved review times and notes
are restored in memory for the same user after reauthentication.

| Check | Baseline | Phase 3A |
| --- | --- | --- |
| Frontend Vitest | 42 passed | 80 passed |
| TypeScript and Vite production build | Passed | Passed |
| Backend pytest (macOS) | 98 passed, one failed | 98 passed, same failure ([#55](https://github.com/aslsumen/DSD---VLM-Annotate/issues/55)) |
| Focused auth and Dataset API pytest | 10 passed | 10 passed |
| Ruff lint / format check | Lint passed, 10 files flagged by format check | Same |
| Fresh SQLite Alembic upgrade/current/check | `d03f1c4ffd30` head, no pending operations | Same |
| FFmpeg + mock smoke | 26/26 | 26/26 |

The Chrome evidence and Playwright reproductions for the local review are stored outside the Git
diff. The browser checks use isolated SQLite databases, synthetic accounts and generated video.
Auth ON covers fail-closed bootstrap, route guards, late responses, revocation and review recovery.
Auth OFF exercises the Alpha flow including the lost enqueue response and serialized polling from
PR #52, full-video playback, a corrected annotation and JSON download.

**Backend dependencies:** Legacy Project, Action, Job, media and annotation endpoints still require
their own authorization and Dataset membership enforcement. The implemented session has server-side
absolute expiry, while the v1.2 inactivity policy remains pending. Browser cancellation cannot undo
already committed writes. The tests use Chromium on macOS, SQLite and the mock detector. Phase 3B
is the independent review gate.

## 2026-11-26 — Phase 3C session review corrections

The independent review rejected candidate `543ac661` on NFR-13 and NFR-12.
On Chrome and WebKit, an End field restored to 1.8 s persisted 2.264 s,
and an unavailable identity check left a retained login without a Sign out control.

- The review draft owns the displayed text. Accept and Reject parse both fields
  at submission, preserve the API's millisecond precision and reject invalid
  or out-of-range input. The submitting candidate's draft fields lock until
  the PUT settles. A late success consumes only that draft and preserves a
  new selection. The historic concurrent-note problem on main has a separate
  local issue draft in the Phase 3C review package.
- Session recovery offers retry, local logout and fresh authentication.
  Logout cancels verification, closes the workspace and clears the stored
  credential before attempting revocation. A failed revocation has a separate
  status message. A late acknowledgement cannot replace a newer login.
- An explicit logout generation clears in-memory drafts across tabs, including
  for a returning user. Expiry and temporary unavailability preserve drafts for
  the same verified user. A different verified user clears the previous drafts.
  Visibility and resume notifications request the existing serialized check.

Local comparison of main `a3fa00cc`, the reviewed candidate and this change:
42/80/100 Vitest tests passed, TypeScript and Vite passed on all three. Backend
pytest reported 98 passed and the same macOS storage case (#55) on each.
Ruff lint passed, Ruff format listed the same ten files, Alembic reported no
drift, and FFmpeg/mock smoke passed 26/26 in each checkout. The Chrome/WebKit
timestamp case now sends and persists 1.8 s. A separate real SQLite/ZIP check
matches both edited bounds (0.125 s and 1.801 s). Both engines passed the
production UI recovery regression and Vite development Strict Mode.

The local review package contains the Alpha replay, evidence by engine,
unchanged independent scripts, the full comparison and a SHA-256 manifest.
Phase 3D is the independent review gate.

## Template for the next entry

```markdown
## YYYY-MM-DD — <theme>

**Goal:**
**Changed:** (files/areas)
**Commands run:**
**Results:** (actual output, pass/fail counts)
**Tests added:**
**Decisions:** (ADR links)
**Open items / blockers:**
```

### 2026-11-28 — session review integration

Merged #51 into the local #56 branch without conflicts and verified both fresh
and populated SQLite upgrades. A failed server logout now leaves its warning
visible on password recovery screens. The new browser regression reproduced
the missing warning before the fix. See [integration results](TEST_PLAN.md#2026-11-28--pr-56-integrated-with-51).

## 2026-12-02 — Native dataset and search workspace (local review)

Based on `cefe275` on `feat/frontend-dataset-search`. The workspace reads membership-scoped datasets, uploads and deletes their videos, paginates search history, and submits one native search per launch. An uncertain launch can be replayed with the original idempotency key. Cancellation acts on active jobs, and retry replaces eligible failed jobs. SearchVideo rows identify each video's job. The server supplies aggregate state, while linked jobs provide fractional progress.

Review loads candidates by search and keeps source-relative, millisecond-precision corrections and same-user draft recovery. Protected source and clip playback use a bearer-authenticated fetch and a revocable object URL. Both buffer the selected file. Dataset export depends on #69. Reusing project IDs for native data would address a different resource. Explicit project links open the dataset list. Historical data conversion was outside this change.

Codex assisted with the implementation and test execution. All changes are local and uncommitted pending contributor review.

### Team scope and evidence

Issue #35 requires one owner per area, tests, documentation and evidence together. The working agreements specify feature/fix branches, imperative commits and review for contract, schema or security work. Issue #67 and the broader #63 were open without a named assignee. The earlier frontend issue #36 had two contributors listed. The fetched branches and open PRs showed no competing migration. PR #60 covers architecture documentation and PR #61 covers export. No separately approved Sprint 4 ownership roster or private team agreements were available. The course checklist records that official FER materials require a team member’s login. The November 30 requirements, design and QA report informed this assessment. The implemented API determines which controls are available.

Use Node 22.12+ and the backend development environment described in the frontend README. From `frontend/`, run `npm test`, `npm run build`, `npm run test:browser`, then `ENGINE=webkit npm run test:browser`. From `backend/`, run `../.venv/bin/python -m pytest -q` and `../.venv/bin/ruff check .`. The browser tests use temporary SQLite databases and generated MP4s. The retry fixture marks one canceled job as a failed worker attempt in test storage, then exercises the production retry endpoint and worker. The OpenLABEL regression uses a separate legacy project fixture. No native export endpoint exists on the base.

The clean baseline had 104 passing frontend unit tests. The migration has 106. Both backend runs returned 203 passed and one macOS storage-path failure. Full backend Ruff output was identical before and after (36 findings, including 35 in migration files). Application-only Ruff passed. The frontend has strict TypeScript checking in the production build and no separate lint command.

During integration, WebKit intermittently rejected an in-memory two-file upload fixture with HTTP 415. Extending the assertion timeout alone did not resolve it. The picker now retains its selection through the upload and the browser suite uses disk-backed MP4s, verifying both stored checksums. These changes were tested together, so the failing condition could not be isolated to one of them.

Both final serial browser suites passed, including reauthentication, SQLite persistence, independent legacy ZIP/OpenLABEL checks, dataset isolation, native mutations, two-source review, and full/clip playback. [Recorded test output](evidence/frontend-dataset-search-20261202.txt).

### November 30 manual QA and Beta dependencies

The priorities below are planning recommendations. The manual report used Safari at `958e119`. Current browser tests use Playwright Chromium and WebKit with the mock adapter.

| Item | Status and severity | Priority | Responsible area and next check |
| --- | --- | --- | --- |
| QA-004, hidden selection | Open. A status filter can hide the selected row while its detail panel stays open. High review risk. The report's separate wrong time after an explicit click was unconfirmed. | P1 | Frontend/QA. Agree on selection or clearing when a filter hides the row. Assert the visible row, source, corrected time and verdict target together. |
| QA-003, interval feedback | Open. Invalid intervals block saving, with feedback after a decision attempt. Medium usability impact. | P2 | Frontend. Test immediate inline feedback, both verdict buttons, no invalid PUT and recovery after correction. |
| QA-001, upload guidance | Open. The UI accepts MP4 filenames. The native ingest route also supports other containers, and the five-minute/HD hint describes a narrower profile than the probe enforces. Medium. | P2 | Frontend/backend. Agree on copy and format enforcement. Test the stated short HD profile and a longer or lower-resolution file. |
| QA-002, candidate thumbnails | Missing. Timestamp tiles remain. Representative frames are required for REV-1. Medium functional impact. | P2 | Backend/media then frontend. Verify an authorized still, outsider denial and a fallback for missing frames. |
| QA-005, exported media | High training-data risk for legacy ZIPs. The report's corrected 14–17 s label fell outside the 6.170–12.393 s preview. This change verifies corrected metadata in legacy export. Reviewed-cut generation is pending. | P1 | Product/export backend. Agree on the media claim. Compare exported frames to the source interval, including corrections outside the proposal and source-end clamping. |
| OBS-001, development dependencies | Reported high toolchain exposure. The November 30 audit recorded two critical and one moderate development findings, zero production findings. Lockfile unchanged. Current advisory counts unverified. | P1 triage | Frontend tooling/QA. Run a fresh full and production audit in a separate change, then rebuild and run both browser suites. |
| OBS-002, note parity | Open product decision. The report found notes in manifest/CSV and omitted in standalone JSON/OpenLABEL. Low until the required field matrix is agreed. Native export awaits #69. | P3 | Product/export backend. Test empty and nonempty notes, escaping, optional negatives and schema validity for every promised format. |
| OBS-003, detector readiness | Open. Registry availability does not establish a working GPU worker. Medium demo risk. | P2 | Frontend for wording, backend/ML for a worker readiness signal. Cover missing configuration, missing engine and a successful compatible worker. |
| NFR-7, cross-video list | Current UI has one cross-video review list with status filters and sorting. There is no video selector to remove. Mandatory behavior covered by the two-video browser case. | Retain | Frontend/QA. Select a candidate in each source and verify the combined list. |
| macOS storage test | Pre-existing backend suite failure for a Windows-style parent path on macOS. No escaped write was established in the source report. | P2 triage | Backend/QA. Define portable storage-key rules and test legitimate nested keys and rejected inputs on supported platforms. |

Proposed frontend follow-up branches are `fix/frontend-review-selection`, `fix/frontend-interval-feedback`, `fix/frontend-upload-guidance`, `feat/frontend-candidate-thumbnails`, `fix/frontend-model-readiness` and, independently, `fix/frontend-dev-dependencies`. Each needs its own owner. NFR-7 needs regression coverage only.

Backend ownership remains with the corresponding areas. #68 covers irreversible decisions and a single authenticated reviewer across searches and concurrent writes. #69 covers dataset-scoped OpenLABEL export and isolation. The dataset/search owner is needed for extending an existing search (DS-7), dataset/search deletion, membership revocation and candidate pagination beyond 1,000. The media owner can supply short-lived range-capable playback for large protected files. Full-file buffering currently limits playback startup and memory use. No real GPU inference or large protected-file performance measurement was part of the browser run.

## 2026-12-03 — Beta verification and review checkpoint

Recovered the isolated browser, backend, engine and audit results. Chrome 158, Chromium 151 and WebKit 26.5 passed the existing integration/session suites. Each reproduced the same four extended acceptance failures. Firefox 153 timed out launching from both cache locations. Edge was absent. The 20-video mock fixture finished 20/20 after restart with 94 candidates. All six object URLs were revoked. Unit tests passed 106/106. Backend returned 203 passed and one baseline storage-path failure. CPU engine returned 39 passed and ten skipped.

### Code review before production corrections

Reviewed the added and removed API types, loaders, route parsing, pages, hooks, tests and docs against HEAD cefe275 and the November 30 specifications. Two publication blockers require frontend changes.

- **Blocking, QA-004.** ReviewPage.tsx lines 122–123 resolved the editor from every candidate while rendering filtered rows. The save at line 241 persisted a hidden candidate even with zero visible rows. Shortcut and automatic navigation also used the complete list. Restrict selection and decisions to visible rows before publication.
- **Blocking, bookmark collision.** HEAD DatasetPage.tsx line 100 used project/action IDs in a datasets/searches hash. The migrated router.ts line 110 interpreted it as native IDs. An authenticated tester opened an unrelated accessible search. Give native links a distinct namespace and send old links to dataset selection.
- **Non-blocking.** Dataset card and search history loaders fan out per search. A single child failure rejects the list (DatasetsPage.tsx line 20 and operations.ts line 9). Restore independent card errors in a follow-up. Immediate invalid-interval feedback and upload guidance remain incomplete. Whole-file Blob playback is expensive on HD recordings despite cancellation and cleanup. Baseline development dependency advisories need tooling triage.
- **External backend dependency.** Two authorized concurrent verdicts returned 200 and the second overwrote the first. Candidates API enforces membership but upserts the verdict and trusts the reviewer field. Beta needs atomic final decisions and video-wide ownership (#68). Native export (#69), thumbnail media and candidate pagination remain missing. The native placeholder safely removes legacy export calls.
- **Removed behavior.** Native search creation replaces action and per-video job fan-out. Native search cancel/retry replaces individual job controls. Dataset/search deletion, extending an existing search on upload (DS-7), browser JSON export, project ZIP history/download and detailed cascade counts were removed. Video deletion still warns and cascades. Search status now precedes review. Auth/session and draft lifecycle remain in place. The former list tolerated missing summary data. A native search only loads the first 1,000 candidates. No other publication-blocking migration regression identified.
- **Nice to have.** Profile repeated full-file playback on a constrained desktop and restore detailed cascade counts where the API supplies them. The real browser and mock-worker checks complement unit tests but do not validate retail Firefox/Edge, GPU inference or deployment.
- **Team workflow.** Feature branch, implementation log, course manual and local evidence align with the working agreements. The external contract and schema belong to their owners. No production backend changes proposed in this branch. Code review by the team and publication approval remain outstanding.

Remaining at this checkpoint: implement the two authorized frontend corrections, rerun affected tests, persist final evidence/matrix and manual checklist. Codex assisted with review and local QA.

### Final verification and approval checkpoint

Native detail links now use `#/workspace/datasets/…`. Historic dataset/search and project links return to dataset selection. The review editor resolves the selected candidate against visible rows, including draft restoration, next-unreviewed and automatic advance. Regression tests cover the old bookmark with colliding IDs and a decision attempt with zero visible rows.

After both corrections, all 106 frontend unit tests passed, TypeScript and the production build passed, and the real-API integration suite passed in installed Google Chrome, Playwright Chromium and WebKit. All three passed both corrected acceptance cases. QA-003 and concurrent finality still fail. The final Chromium scale trace recorded 7 object URLs created and 7 revoked. Results from before the interruption were retained for unaffected backend, engine, session and browser availability checks. The final diff review and whitespace check found no additional publication blocker.

The repository-local author and committer identity and the authenticated GitHub account matched. All work remains local and unstaged. Team review publication is recommended after contributor approval. Beta sign-off remains outstanding.

[Coverage matrix, browser results and manual checklist](QA_FRONTEND_DATASET_SEARCH_BETA.md) · [Final test output](evidence/frontend-dataset-search-beta-20261203.txt)

### 2026-12-03 — Installed Firefox regression follow-up

Firefox 161.0.1 passed search cancellation, selective failed-job retry, lost-response idempotency, cross-tab sign-out and account replacement, transient network recovery and media cancellation and cleanup. The geckodriver harness reused the disposable API, database and storage fixtures. Browser fault injection ran at the fetch boundary. The manual instance on port 18765 was outside the run. Codex assisted with the QA changes. [Comparison and reproduction commands](QA_FRONTEND_DATASET_SEARCH_BETA.md#installed-firefox-integration-and-regression-follow-up) · [Test output](evidence/firefox-regressions-20261203.txt)

### 2026-12-03 — Manual Safari acceptance and publication checkpoint

The contributor completed personal acceptance in native Safari. Four searches produced 117 candidates. The tester processed a 20-video dataset, including three five-minute HD uploads, and reviewed 69 candidates in one combined list. All three role workflows, dataset isolation, independent search progress and partial cancellation, QA-004, legacy bookmarks, review controls and saved corrections were manually verified. Invitation delivery and empty dataset name validation remain unconfirmed in this session. Native Safari WebDriver remained blocked before navigation. The automated record includes the latest installed Firefox regression passes.

Kept QA-001–QA-005 aligned with the November reports. QA-005 now also records the in-app proposal preview after a timestamp correction. Recorded provisional QA-006 for retaining the private dataset route across explicit logout and login as another user. Access denial worked. A future navigation fix should preserve same-user expiry recovery. Recorded the timeline legend, cancellation summary, stale Users copy and USR-3 membership UI, and optional ordinary-refresh draft persistence separately.

Fetched origin and compared the remote-tracking refs. None changed. The feature branch and origin/main both point to cefe275. Local main at 958e119 is seven commits behind origin/main. The fetch found no remote branch with the local feature branch name. Issues #67, #68 and #69 were open at verification.

**READY for team review. NOT READY for Beta release.** Server-enforced finality and video-wide reviewer ownership (#68), dataset-scoped export (#69), membership management, real VLM validation and the remaining mandatory acceptance work stay open. The QA consolidation and PR draft used AI assistance. Publication awaits contributor approval. [Manual QA and coverage](QA_FRONTEND_DATASET_SEARCH_BETA.md#manual-safari-acceptance--3-december-2026)

### Publication preview refinement

Condensed the proposed PR body and kept browser versions, reproduction commands and detailed scenarios in the QA report. The findings table and continuous integration follow-up retain the open work. Clarified that the current backend overwrites final decisions in violation of REV-3. The explicit FIREFOX_BINARY override passed the installed Firefox manager smoke on disposable fixtures. [QA report](QA_FRONTEND_DATASET_SEARCH_BETA.md) · [Firefox smoke evidence](evidence/firefox-regressions-20261203.txt)

## 2026-12-03 · Local review workflow follow-up for the customer meeting

The original UX build used the published PR #73 head (`fc8dc95`). The account switch clears the outgoing private route and drafts. Same-user recovery retains both. The review editor validates the input strings as they change. It labels the stored preview separately from the model and annotation bounds, and the timeline has a text legend in both themes. Search detail reports canceled and failed jobs separately where evidence exists. History uses neutral wording. Upload, Users and password-recovery guidance now describes the available workflow.

The bearer destination correction belongs to the separate local PR #73 checkout. A temporary copy combined the two sets of edits for validation without a checkpoint commit. Backend source, membership APIs and export contracts have no changes in this follow-up. [QA coverage and outstanding dependencies](QA_FRONTEND_DATASET_SEARCH_BETA.md#local-frontend-follow-up-for-the-december-4-demo) · [Verification record](evidence/frontend-review-ux-20261203.txt)

### Manual Safari publication checkpoint

The tester passed all ten combined-build acceptance areas, including recovery of the selected candidate and draft, both protected playback modes, and six accessible candidates after partial cancellation. No new functional regressions were reported. Automated evidence comes from the earlier unit and Chromium runs. OBS-001, server review finality (#68), native export and reviewed clips (#69), membership lifecycle, account delivery/recovery, thumbnails, pagination and real-worker readiness remain open. [Manual Safari results](QA_FRONTEND_DATASET_SEARCH_BETA.md#manual-safari-acceptance-combined-build)

### Local reconciliation after PR #74

Both worktrees now use main at `eda4681`. Dataset history retains API counts
and blended progress, neutral wording for ambiguous outcomes, and the upload
guard. Review retains the two-entry media cache and visible successor selection.
The shared search helpers keep the cancellation distinction alongside #74's
removal of obsolete helpers. The independent security change still validates
media destinations before fetching. All three builds passed frontend unit,
TypeScript and production checks. The combined build passed focused Chromium
checks. The earlier Safari acceptance remains evidence for its original build.
[Commands, counts and coverage](evidence/frontend-review-ux-20261203.txt)

### Local reconciliation after PR #75

Both branches were realigned to `6cc1521`. PR #75 introduced native dataset
export. The security branch allows its exact authenticated download route,
and the UX harness keeps dataset ZIP coverage alongside the review regression
suite. Corrected clip recutting and broader export acceptance remain open.
The four manual Safari passes and non-blocking filter reset apply to
`eda4681`. [Verification evidence](evidence/frontend-review-ux-20261203.txt)

## 2026-12-04 — Reversible review, Gemini prompt refinement and Gemini grounding adapter

**Goal:** close the three requested increments on top of `main` `6cc1521`.

- **Reversible review (REV-3 overridden by the new product decision).** The backend already
  accepted `PUT`/`DELETE /candidates/{id}/annotation`; the review page now keeps accepted and
  rejected candidates editable (`readOnly` only for another reviewer's video) and adds
  **Clear decision**, which deletes the annotation and returns the candidate to *unreviewed*.
  The reviewer and updated timestamp are refreshed on every change. Tests:
  `backend/tests/test_review_reversible.py`, `frontend/src/lib/reviewReversal.test.ts`.
- **Prompt refinement via Gemini.** New `POST /api/v1/prompts/refine` (optional
  `instructions`), a temporal-grounding system prompt, JSON parsing with fence tolerance and
  stable error codes (`GEMINI_NOT_CONFIGURED`, `GEMINI_RATE_LIMITED`, `GEMINI_TIMEOUT`,
  `GEMINI_INVALID_RESPONSE`). The new-search page adds an optional guidance field plus
  **Improve prompt**, a proposal preview with improvements/suggestions and Apply/Discard.
  Tests: `backend/tests/test_prompt_refinement.py`,
  `frontend/src/lib/api.promptRefine.test.ts`.
- **Gemini grounding adapter.** `backend/app/adapters/gemini.py` implements the
  `VLMAdapter` contract with free-tier-friendly frame sampling: 1 fps, 512 px max side,
  600 frames per `generateContent` batch, timestamps in the prompt, interval validation
  and token-usage accounting. Registered as `gemini` (available only when a key is
  configured). Tests: `backend/tests/test_gemini_adapter.py`.
- **Environment fixes found during verification:** added the missing `jsonschema` dev
  dependency to `requirements.txt`/lock, fixed the ruff import-order failure, and fixed the
  Windows SQLite path normalization (`sqlite:///C%3A/...` -> `sqlite:///C:/...`).
- **Gemini live verification (2026-12-04).** With a local, git-ignored `.env` key:
  `POST /api/v1/prompts/refine` returned HTTP 200 in 28.7 s with
  `gemini-3.6-flash`, a valid refined prompt, improvements and suggestions; the direct
  grounding adapter on a 4-second local video returned one valid interval (`0.0-4.0 s`)
  in one request with 4,601 prompt + 69 output tokens (4,906 total). No key is printed
  or committed.
- **VideoJev real-model verification (attempted, network-blocked).** The engine runtime
  was installed in `video_grounding/.venv` (Python 3.11, torch 2.8.0+cu128,
  torchvision 0.23.0, transformers 5.14.1) and reports
  `torch.cuda.is_available() == True` on the RTX 4060. The 65 engine tests pass after
  fixing a Windows-only path separator in `heldout_bench.py` (`str(relative_to)` ->
  `.as_posix()`). The HuggingFace snapshot metadata was fetched, but the 9 GB of
  sharded weights could not be completed: throughput from `huggingface.co`/its CDN
  collapsed to 0.01-2.3 MB/s and the transfer repeatedly timed out. No weights,
  footage or keys are committed; the failed download stayed under the ignored
  `models/` directory. Real VideoJev inference remains **not confirmed** in this
  environment; live Gemini verification is confirmed above.

## 2026-12-07 — Dataset members, candidate thumbnails and large review queues

**Goal:** Beta frontend items for dataset and account screens (QA-002, USR-3, queues past the API limit).

**Changed:** `frontend/src` (`MembersPanel`, `InviteDialog`, `CandidateThumbnail`, `lib/members.ts`,
`lib/thumbnails.ts`, `api.searchCandidates`, review/search/dataset/users pages), `frontend/qa/dataset-ui.cjs`.
No backend change. Review conflict rules are untouched.

**Decisions:**
- Thumbnails are decoded in the browser from preview clips because no frame route exists. One cache per review
  screen, so pictures are dropped with the session.
- The picture shows the model proposal, which the clip always contains; corrected bounds stay in the label.
- The 1,000-row limit is worked around with the existing status filters instead of waiting for an `offset`.

**Open items / blockers:**
- Membership removal: no `DELETE` route.
- Password reset / session refresh: `feat/auth-refresh-reset` is not merged; no UI built against it.
- Invitation delivery (manual link) and expected queue size need Product confirmation.
- Retail Safari / mobile checks of thumbnails not run.

**Results:** 161 frontend unit tests and the build pass; Chromium and WebKit browser suites pass except REV-3
and the Chromium scale step, which fail identically on `main`. Firefox did not start locally.
[Evidence](evidence/beta-dataset-ui-20261207.txt)

## 2026-12-08 — PR #79 review changes

**Changed:**
- A decision saved on the review screen now overrides loaded rows only until a load that started after it, so
  **Load more** shows the server state (including a decision cleared elsewhere).
- A server or network failure of a supplemental candidate request keeps the rows already read and offers
  **Retry**; access errors still fail the load. A response body cut off mid-download is reported as a network
  error, and an interrupted error response keeps its HTTP status.
- The invitation's "add this person" step is shown only for roles that need a dataset membership.
- REV-1 is marked partial: preview playback extends beyond the candidate interval (existing behaviour).

**Limitation:** a refresh that fails partially lists only the rows it received until **Retry** succeeds.

**Results:** 176 frontend unit tests and the build pass. Chromium and WebKit browser suites pass except REV-3
(#68). The stale verdict and the invitation step were first reproduced on the previous code. [Evidence](evidence/beta-dataset-ui-20261208.txt)

## 2026-12-08 — Gemini code-review fixes and controlled batching evaluation

- **Exhaustive Gemini selection.** `GeminiAdapter` no longer applies
  `request.max_candidates` after validation. All validated intervals reach the worker; the
  worker sorts exhaustive proposals by `(-score, start_seconds)` and only the non-exhaustive
  path uses the candidate cap. Tests cover 0, 12 and 13 valid events, including a 13th event
  at t=24 s with confidence 0.99 that must rank first after the worker's score sort.
- **Boundary telemetry.** Candidate jobs persist an internal `diagnostics_json` object and
  expose an optional `diagnostics` field on `GET /api/v1/jobs/{id}`. It records
  `provider_raw_count`, `adapter_validated_count`, `worker_ranked_count`, adapter batches,
  provider requests and token usage, and is also emitted as the structured
  `candidate_proposal_diagnostics` INFO log. The field is additive; the reviewer-facing
  candidate contract is unchanged.
- **Prompt fidelity.** The prompt-refinement system prompt now forbids adding actors, objects,
  body parts, mechanisms, completion states or other unstated details in `refined_prompt`;
  optional details must go in `suggestions`. The UI still requires explicit Apply before a
  search, and plain prompts remain fully usable.
- **Controlled evaluation.** `scripts/evaluate_gemini_grounding.py` generates the 54 s
  synthetic video in the system temporary directory, then compares single-batch and 12 s
  windowed batching. Result with the available Flash-Lite model (3.6 Flash was returning
  503/504 during the run): single-batch adapter recall 53.8% (7/13), 1 false positive,
  8.4 s, 59,396 tokens; windowed 46.2% (6/13), 0 false positives, 38.9 s, 60,320 tokens.
  Both had 100% adapter retention and zero duplicates. **Recommendation: keep single-batch
  as the Beta default; windowed batching needs real-footage validation before enabling.**
  Evidence: `docs/evidence/gemini-controlled-eval-2026-12-08.md`.

## 2026-12-08 — Dataset-scoped exports, candidate paging, thumbnails and membership revocation

**Goal:** the four backend asks raised in frontend review (PR #79) so the reviewer UI can stop loading every
candidate at once, show a frame per candidate, and manage memberships — plus the dataset export the frontend
placeholder was hiding.

- **Candidate paging.** `GET /api/v1/searches/{id}/candidates` and `GET /api/v1/projects/{id}/candidates` take
  `offset` (default 0) alongside the existing `limit` (1…1000, default 200), applied after the filters. The order
  gained a final `id` tiebreaker (`video_id`, `start_seconds`, `rank`, `id`) so a page boundary inside a tie can
  neither repeat nor skip a row; offsets past the end return `[]`. Files: `backend/app/api/searches.py`,
  `backend/app/api/candidates.py`.
- **Candidate thumbnails.** New `GET /api/v1/candidates/{id}/thumbnail` returns one JPEG frame from the middle of
  the candidate interval (`image/jpeg`, `Cache-Control: private, max-age=86400`, `ETag`). It is extracted per request
  and **never written to storage**, because a thumbnail file under `clips/` would be collected by the orphan sweep
  (which only keeps keys recorded on a `Candidate` row). Extraction failure is `404 THUMBNAIL_NOT_AVAILABLE` with
  `details.error`, not a 500. Files: `backend/app/api/candidates.py`, `backend/app/services/media.py`,
  `backend/app/deps.py`.
- **Dataset-scoped exports.** `POST /datasets/{id}/exports` (202, joins an already-pending export for the same
  `include_unreviewed` instead of starting a second one), `GET /datasets/{id}/exports`, and the existing
  `GET/DELETE /exports/{id}` + download re-scoped to dataset access. Migration `0008`/`a7e3d1c5b9f2` makes
  `dataset_exports.project_id` nullable, adds `dataset_id` and `ck_export_exactly_one_scope`; the downgrade deletes
  dataset-scoped export rows first because they cannot satisfy the restored `project_id NOT NULL`.
- **Membership revocation.** `DELETE /datasets/{id}/members/{user_id}` (204) removes the membership and keeps the
  user's annotations for the audit trail; `404 MEMBER_NOT_FOUND` when they are not a member, and a `dataset_admin`
  may only revoke an annotator and never themselves (`403 FORBIDDEN`). File: `backend/app/api/datasets.py`.
- **One migration only** (`a7e3d1c5b9f2`, the head at the time); paging and thumbnails are pure query/param work.
  The head is now `f3c8b1a6d4e2` — `d8f2b6c1a9e4`, `e7c1a4d9b2f6` and `f3c8b1a6d4e2` landed after this entry.
- **Tests.** `backend/tests/test_searches.py` grew to 65 functions with four paging tests (offset without gaps or
  duplicates against the unpaged order, offset past the end, offset after filters, the documented total order);
  `backend/tests/test_dataset_authz.py` to 18 with the thumbnail matrix and three revocation tests (revoked access,
  role guard, annotations kept); `backend/tests/test_storage_gc.py` to 13 (the sweep's in-use checks and the
  reused-id cases); new `backend/tests/test_dataset_export.py` (5).
- **Verification:** the suite is at **234 collected** (233 run, one skipped without `GEMINI_API_KEY`); the
  arithmetic is 225 `def test_` functions − 3 parametrised + 6 + 4 + 2 cases. Not re-run for this document.

**Known gaps after this increment:** the SPA consumes the dataset-scoped export routes (its export screen was
rebuilt on them) but not the other three (it calls `/searches/{id}/candidates?limit=1000` and has no thumbnail
helper; `fetchMedia` in `frontend/src/lib/api.ts` allowlists media paths and would reject a thumbnail URL until it
is added; there is no members screen), rerunning a search for newly uploaded videos is still unimplemented (PB-52),
the candidate lists carry no total count, and reviewer identity is still taken from the request body rather than the
session.

## 2026-12-09 — Member removal, server thumbnails and full candidate paging

**Goal:** use the three routes added on 2026-12-08 (PR #81) in the dataset and review screens (USR-3, USR-4, QA-002,
large queues).

**Changed:** `frontend/src` (`api.searchCandidates`, `api.removeMember`, `candidateThumbnailUrl`, `fetchMedia`
allowlist, `lib/thumbnails.ts`, `lib/members.ts`, `MembersPanel`, `CandidateThumbnail`, review and search page
banners), `frontend/qa/dataset-ui.cjs`. No backend change.

**Decisions:**
- Candidates are read in pages of 1,000 with `offset` until a page is incomplete, as `listSearches` already does,
  because the listing has no total. Rows are deduplicated by id in case the search adds one between two pages.
  This replaces the per-status reads and **Load more**.
- A failure of a later page on the server or network side keeps the rows already read (with **Retry**); the first
  page, access errors and cancellation still fail the load, as before.
- Thumbnails are kept as data URLs (no release needed) in the per-screen store; four reads at a time because each
  one runs ffmpeg on the server. The frame comes from the source video, so the clip status no longer matters.
- The **Remove** button follows the API rules: Administrators remove anyone; Dataset Administrators remove Annotators
  only and never themselves. A member already removed elsewhere (`404 MEMBER_NOT_FOUND`) reloads the list with a note.

**Open items / blockers:**
- Password reset / session refresh: `feat/auth-refresh-reset` has no PR yet; the reset token is not delivered
  outside the server log, which needs a product decision.
- Pending invitations cannot be listed or revoked.

**Results:** 192 frontend unit tests and the build pass. Chromium and WebKit: dataset UI (8), integration (14),
review UX (5) and session recovery (4) pass; one WebKit integration run of four timed out and passed on the three
reruns. [Evidence](evidence/beta-dataset-ui-20261209.txt)

**Review fixes (same day):**
- A candidate inserted before the offset between two pages was dropped silently (the shifted row was deduplicated and
  the total, read first, still matched). A row seen twice now restarts the read, three times at most, then the
  screens warn with **Retry**. The unit test that expected the old length now expects the new candidate.
- Removing an Administrator member no longer claims to revoke access: Administrators open every dataset.
- `videoReviewers` builds the video → first reviewer table once per list change; the review list looked it up by
  rescanning the whole list for each row, which full paging made quadratic (about 85 ms per render for 10,000 rows,
  measured in review).
- Results: 197 unit tests and the build pass; dataset UI (9) in Chromium and WebKit, integration (15) in Chromium,
  review UX (5) and session recovery (4) in both. The new paging tests fail on the previous code.

**Second review (same day):**
- A new read that failed on its first page emptied the review list: the rows of the interrupted read were dropped and
  any failure at offset 0 was treated as the initial load failing. The rows of earlier reads are now kept and returned
  with the failure (5xx, network); access errors and cancellation still fail the load. A read that completes stands
  alone, since rows from earlier reads may have been deleted since.
- When the list changed during every read, the search page showed "N of N candidates are loaded" next to "some may be
  missing". It now gives the known count only.
- Results: 204 unit tests and the build pass (the four new reread tests fail on `e22d746`); dataset UI (11) in Chromium
  and WebKit, integration (17) in Chromium.

**Third review (same day):**
- A read stopped at the page where it saw a repeated row, so on a list of more than two pages that changed during
  every read, the later pages were never loaded and the search page showed a stale total (for example "2001 of 3005").
  Each read now goes to the last page, and when the list changed (`CANDIDATES_CHANGED`) both screens show only the
  number loaded.
- Results: 206 unit tests and the build pass (the new 3,005-row test fails on `11e8be2`); dataset UI (11) in Chromium
  and WebKit.

**Fourth review (same day):**
- The search title and the Done step still read "3007 candidates in 1 video" when the list had changed. They now say
  "3007 candidates loaded from 1 video" and "3007 candidates loaded" (`candidateCount` in `lib/search.ts`).
- When a page failed (503) after a shift had been seen, only the 503 came back, so both screens showed "1999 of 3005"
  from the stale total. `searchCandidates` now returns `changed` beside `partialError`, true when the list shifted
  during every read or when a failure ended the loading after a shift (a later complete read without a shift clears
  it); the screens use it instead of the error code, so they show the loaded count with the 503 and **Retry**.
- Results: 207 unit tests and the build pass (eight paging tests that check `changed` fail on `bcb4c61`); dataset UI
  (11) in Chromium and WebKit, integration (17) in Chromium.

**Fifth review (same day):**
- Adding and removing a member shared one `busy` flag, so during a removal the add button read "Adding…" behind the
  dialog. The flag now names the running operation: both forms stay locked, and only the dialog says "Removing…".
  A browser check holds the DELETE request and reads both buttons; it fails on the previous panel.
- The README and the JSDoc described `changed` more broadly than the code: a later complete read without a shift
  clears it. Both now say so.
- Full WebKit integration is intermittent on this branch: the reviewer saw 1 pass in 3 (a reject that got no
  "Candidate rejected." within 6.5 s, and an end field reading 2.264 right after 1.2 was typed); here 6 passes in 7
  (one accept whose save got no response within 6.5 s, in the Refresh check). `main` passed 4 in 4 (3 here, 1 for the
  reviewer). The failures are on the review screen, where the branch changes only the reviewer lookup and the
  banner; thumbnails, now made by ffmpeg on the server four at a time, are the main runtime difference, but the
  cause is not established. `QA_TRACE=<folder>` now keeps a Playwright trace of a failing check; four traced runs
  all passed, so no trace has been captured yet.

**Sixth review (same day):**
- The Refresh check started `waitForResponse`, awaited the click, then the response. A response wait that timed out
  during the click was an unhandled rejection, so Node exited before `QA_TRACE` wrote the archive. The click and
  the response are now awaited together (accept and Refresh). The same pattern predates this branch in
  `qa/integration.cjs`, `qa/beta.cjs` and `qa/session-recovery.mjs`; it is left as is there.
- The removal check asserted a disabled Add member button while the e-mail field was empty, which disables it
  anyway. It now types an address first, checks that the button is enabled, then disabled during the removal, and
  enabled again after it.
- Checked by mutation in Chromium: without `busy !== null` on Add member the removal check fails; with Accept
  always disabled, the Refresh check fails and a trace archive is written.

**PR #90 review (2026-12-10):**
- Keyboard focus could leave the member-removal confirmation: Shift+Tab from Cancel reached the "Remove …" button
  behind it. `Dialog` (shared by six dialogs) now moves focus itself on every Tab and Shift+Tab, wrapping at both
  ends (`trappedFocus` in `lib/focus.ts`). It does so for every move, not only at the ends, because WebKit, like
  Safari, skips buttons on Tab by default and left the dialog for a page field. While every control is disabled
  (a removal in flight), focus stays on the dialog itself. `onClose` is read through a ref: the effect depended on
  it, and a parent that passed a new function on each render sent focus to the page behind and back.
- A thumbnail whose row was canceled while `toDataUrl` converted its bytes still entered the screen's cache. The
  store now checks the signal after extraction, before caching.
- The browser check of the removal now reads the focused element: Cancel first, Tab and Shift+Tab inside, and the
  dialog itself while the removal runs. With the previous `Dialog` it fails in Chromium (focus on "Remove …").
  The new thumbnail test fails on the previous store.
- Results: 214 unit tests, type check and build pass; dataset UI (11) in Chromium and WebKit; full integration (17)
  in Chromium; review UX (5) and session recovery (4) in both. The WebKit intermittence reported in the review
  (2 passes in 3, a review note found empty after an authentication outage) is still open.

**PR #90, second review (2026-12-10):**
- Confirming a removal with Enter disabled both dialog buttons: Chromium then dropped focus to `BODY`, WebKit kept
  it on the disabled button, and the dialog got it back only at the next Tab. A `MutationObserver` in `Dialog` now
  moves focus to the dialog as soon as the focused control is disabled or removed. The previous check pressed Tab
  before reading focus; it now reads focus first.
- After a removal, `Dialog` gave focus back to the row's Remove button, which then left with the row (`BODY` in
  Chromium, `main#main` in WebKit). `Dialog` takes an optional `returnFocus`; the members panel passes the e-mail
  field after a removal (also when the member was already gone), and Cancel or Escape still return focus to the
  opening button. The video deletion dialog had the same loss and now gives focus to the Videos heading.
- The browser check drives the removal from the keyboard (Enter to open, Escape to cancel, Tab and Enter to
  confirm) and reads focus at each step. Checked by mutation: without the observer it fails in Chromium (`BODY`)
  and WebKit (`Removing…`); without `returnFocus` it fails in both. The integration lifecycle check reads the focus
  after a video is deleted.
- The click-then-response pattern is gone from the remaining suites: `boundary`, the search start retry and the
  failed-video retry in `qa/integration.cjs`, the accept in `qa/beta.cjs` and the two waits in
  `qa/session-recovery.mjs` now await the click and the network event together.

**PR #90, third review (2026-12-10):**
- During a video deletion only "Delete video" was disabled: Cancel, Escape or a click outside closed the dialog
  while the DELETE went on, so the deletion looked canceled. `Dialog` takes `busy`: Escape and a click outside do
  nothing while it is set, and the backdrop keeps focus in the dialog (a click on it otherwise moved focus to
  `BODY`). The video, new dataset and invitation dialogs pass it and disable their Cancel button; the invitation
  case also lost the one-time link. The member dialog passes it too.
- `holdDialogRequest` in `qa/integration.cjs` holds the request a dialog starts and checks that Cancel is disabled,
  that Escape and a click outside leave the dialog open, and that focus is on it; it then releases the request. It
  runs for the dataset creation and the video deletion (then focus on the Videos heading) and, in the dataset UI
  check, for the invitation. On a failed check it still releases the request, so the context closes cleanly and
  `QA_TRACE` keeps the trace. Checked by mutation in Chromium: without the `busy` guard in `Dialog` the review UX
  and dataset UI checks fail ("the dialog stays open"); with the previous video dialog the deletion check fails.
- `qa/beta.cjs --scale` recorded the absolute URL that `fetchMedia` passes to `fetch` while checking for an API
  path, so the stream abort was never recognized and the check timed out. It now records the path. `fetchMedia`
  already passed `url.href` on `main`.
- The evidence file said the standard suite includes the Beta checks; they need `--beta`.

**Branch review before re-requesting review (2026-12-10):**
- The new dataset and invitation forms have one field and no submit button inside the form, so Enter submits them
  even while Create is disabled. `create()` and `send()` had no busy guard: a second Enter during the request
  created a second dataset or invitation. Both now return while busy. `holdDialogRequest` presses Enter in the
  dialog's field during the held request and checks that one request was sent; without the guards it fails in
  Chromium for both forms ("2 !== 1"). The defect predates this branch.
- `videoReviewer` was only used by its tests and is removed; the test reads `videoReviewers` instead.
- The `holdDialogRequest` comment described its return value wrongly.
- Not changed: the search page still reads every candidate page on each 2.5 s refresh while a search runs, only to
  count review states (several requests per refresh above 1,000 candidates). A follow-up could use
  `candidates_total` and `reviewed_total` while the search is active.
## 2026-12-10 — Uploads spool to a temp dir the launcher controls

**Goal:** dataset video uploads failed with `400 HTTP_400` / "There was an error parsing the body" for files over
1 MB, and worked only after `TEMP`/`TMP` were repointed at a writable directory by hand.

**Cause.** Starlette spools every multipart part over 1 MB to a real file in the system temp directory
(`spool_max_size = 1024 * 1024`, `SpooledTemporaryFile(max_size=…)` in `starlette/formparsers.py`). When that write
raises `OSError` — temp dir missing, read-only, full, or held by antivirus — FastAPI's blanket handler
(`fastapi/routing.py:495-499`, `except Exception`) turns it into a bare 400 with that message, so the request never
reaches `ingest_video` and nothing is logged. Malformed multipart is excluded: it would surface as
`"Invalid multipart data."`, and an oversized file part is never size-checked at parse time.

**Changed:**
- `scripts/vlm.ps1` — new `Use-DataTempDir` runs on `start`, before the API and worker are spawned: it creates
  `<data dir>/tmp`, writes a 2 MB probe file to prove the directory is writable (and throws naming the directory
  otherwise), then sets `$env:TEMP` and `$env:TMP` so both child processes inherit it.
- `docs/INSTALLATION_MANUAL.md` — §3.2 describes the Windows temp dir and why it exists; §8 gained a row for
  `400 HTTP_400` "There was an error parsing the body" on upload.
- `.gitignore` — `.tmp/` ignored (the hand-made directory from the debugging session).

**Verification:** confirmed by the user's own run, not by this session — the same 11 MB upload that returned 400
before returned `201 Created` once `TEMP`/`TMP` pointed at a writable directory, with the API and worker restarted
through `scripts\vlm.ps1 start`. The shell executor here is a no-op, so the script was not executed or tested, and
the probe's 2 MB write was not exercised.

**Decisions / trade-offs:** Windows only. An earlier revision also changed `scripts/vlm.sh` (a `TMPDIR` export plus
the same probe); it was reverted because macOS already worked, the change could not be tested from this session, and
it would have moved a working platform's temp files into the data dir. The temp dir lives under `VLM_DATA_DIR` rather
than a fixed `.tmp` at the repository root, so it follows the data source (including `-EnvFile`/`VLM_DATA_DIR`
overrides) and is covered by the same backup/cleanup boundary as uploads and logs. The launcher sets the variables
for the child processes only; starting `uvicorn` by hand still depends on the machine's temp dir, which the
troubleshooting row documents.

**Open items / blockers:** no automated test covers the temp-dir setup (the script has no test harness); the 2 MB
probe adds a start-up write; uploads spool to the data drive, so a full data volume now fails uploads earlier than
before; and a spool file left behind by a crashed API is never pruned, since `storage_gc` only sweeps `storage/`.

## 2026-12-11 — Setup can no longer hang inside pip

**Goal:** `scripts\setup.ps1` stopped after `Requirement already satisfied: pip in .\.venv\Lib\site-packages (26.3.1)`
and never printed anything again, so `start` could not be reached.

**Cause.** That line is the whole output of the first pip call (`pip install --upgrade pip`); the stall was either in
it (pip's exit-time version check against an unreachable index) or in the second call
(`pip install -r backend\requirements.lock.txt`), which had printed nothing yet. pip is silent while it retries a
dead index, waits on the shared HTTP cache lock left behind by a killed install (the symptom already listed in
`README.md` troubleshooting), or waits on a socket that never answers. Neither call was bounded, and
`$ErrorActionPreference = "Stop"` does not apply to native executables, so a failed `pip --upgrade pip` was not even
noticed.

**Changed:**
- `scripts/setup.ps1` — both pip calls now carry `--disable-pip-version-check --no-input --timeout 20 --retries 2
  --no-cache-dir`, spelled out on each call rather than held in an array, so the script reads the same as `setup.sh`.
  The self-upgrade is a warning, not a fatal error, because the lockfile is normally already satisfied and setup must
  still work offline; the lockfile install throws with the exit code and a pointer to the troubleshooting row.
- `scripts/setup.sh` — the same flags in a `PIP_FLAGS` variable, same asymmetry: the self-upgrade failure only
  warns, the lockfile install exits 1. `--no-cache-dir` is the flag that makes a stale cache lock irrelevant.
- `README.md` troubleshooting row "`pip install` stalls silently" — now names the flags the scripts pass and the
  `-SkipInstall` / `SKIP_INSTALL=1` escape hatch.
- `docs/INSTALLATION_MANUAL.md` §2 — same explanation in prose.

**Verification:** none from this session — the shell executor here is a no-op (confirmed again: `ops_bash` returns
exit 0 with empty output and no side effects), so neither script was run. Static check only: `pip install` accepts
all five flags, and both scripts still parse as before (the change is inside an existing `if` block). Verified
separately that the install step is currently a no-op: all 59 pins in `backend/requirements.lock.txt` match the 60
`dist-info` directories already in `.venv/Lib/site-packages`, so `-SkipInstall` is safe on this machine.

**Decisions / trade-offs:** `--no-cache-dir` costs a re-download whenever a wheel is genuinely missing, which is why
it is paired with the skip switch rather than used alone. `--timeout 20 --retries 2` bounds a dead index at roughly
a minute per requirement instead of pip's default 15 s × 5 retries. Keeping the self-upgrade non-fatal was chosen so
an offline machine can still finish setup; the alternative (hard fail) would break the documented offline path.

**Open items / blockers:** the real cause on the reporting machine is still unidentified — the bounded flags turn a
silent hang into an error message, they do not prove which of the four candidates it was. If it recurs, the pip
output will now say which phase failed. No automated test covers either setup script.


## 2026-12-11 — Session refresh rotation + password reset API (PR #95)

**Change:** `POST /api/v1/auth/refresh` (rotation, 24 h Beta grace) and
`POST /api/v1/auth/password-reset/request` + `/confirm` (hashed single-use tokens; confirm burns all open
links and revokes all sessions; password policy shared with bootstrap/invitation and checked before the token
is claimed). Alembic history linearized: single head `f2a7b3c9d1e4`, `downgrade -1` restored.

**Verification:** 34 tests in the auth suites green locally; Ruff clean; CodeQL green. Concurrency claims
tested through the routes with a `_consume_after_select` race helper (row consumed between SELECT and UPDATE:
refresh → 401, confirm → 400, two-link race → 400).

**Decisions / trade-offs:** 24 h grace kept for Beta (Judith, 2026-12-10); the 2 h inactivity rule goes to the
customer on Dec 18. Dev token delivery via `VLM_AUTH_DEV_LOG_RESET_TOKENS` (off by default, logged at WARNING
so it survives uvicorn's default log config); no mail transport, links handed over manually.

**Open items / blockers:** rate limit on the reset-request route, expired-token pruning, successor revocation
on rotated-token reuse (follow-up issue), reset/refresh UI (Emma, from the updated contract).

## 2026-12-19 — Independent audit remediation: fail-closed security, hygiene, honest docs and course deliverables

**Trigger.** An independent read-only audit of `main` @ `1896816` on 2026-12-19 confirmed the core product and tests
but found: default/open authentication and legacy project API exposure under auth, path leaks on public diagnostics,
no rate limiting, an undeliverable self-service reset path, a false-positive `VideoJevAdapter.is_available()`,
hardcoded recording password, a test temp-tree leak, corrupted mixed-encoding evidence, and stale/contradictory
documentation/registers. Vite `7.3.7` was also the subject of GitHub Dependabot critical alert #36.

**Branch:** `fix/audit-remediation`, created from `main` `1896816`.

- **Phase 1 (`778d5f3`):** fail-closed `auth_required=True`; launchers `.ps1`/`.sh` default to auth-required + empty
  static token + Alembic authority and print the active mode, with explicit `-OpenLocal`/`--open-local`; `.env.example`
  baseline updated; legacy `/projects*` and project-owned/shared resources require a manager session (401 anon / 403
  annotator); static API token = API-only admin; `/adapters` + `/system/media` auth-gated and path-redacted; API docs
  disabled under auth-required unless `VLM_EXPOSE_API_DOCS=true`; health returns dialect only; rate-limit middleware on
  login/reset/refine (429 + Retry-After); security headers; reset request returns 501 `EMAIL_DELIVERY_UNAVAILABLE` by
  default with admin-generated single-use links retained and dev-log opt-in preserved; `VideoJevAdapter` availability
  now requires importable `video_grounding` + `torch` + valid config (honest `videojev-4b-unavailable`); Vite upgraded
  `7.3.7 → 7.3.8` (Dependabot #36 advisory; `npm audit` 0). New `tests/test_security_matrix.py` (full-role/public/
  legacy matrix) and `tests/test_rate_limit.py`; updated dataset-authz, review-ownership/migration, reset and VideoJev
  tests. **Verified:** backend ruff clean; **511 passed, 9 skipped in 172.37 s**; frontend **27 files / 323 tests**,
  `npm run build` OK; engine suite unchanged (97 passed on 2026-12-19 audit).
- **Phase 2 (`e464e00`):** conftest disposes DB and removes its temp tree at session finish/atexit (zero leftover
  `vlm-annotate-tests-*` after runs); recording script derives an ephemeral per-run password (or `VLM_DEMO_PASSWORD`)
  instead of a literal; `docs/evidence/session3-browser-qa.txt` recovered to clean UTF-8 with no NUL bytes, and the
  other legacy UTF-16/BOM evidence `.txt` files normalised to clean UTF-8 line endings. `node --check` passes.
- **Phase 3 (this documentation commit):** truth pass across README, TEST_PLAN, INSTALLATION_MANUAL, REQUIREMENTS,
  FINAL_MVP_SCOPE, ACCEPTANCE_TEST_REPORT, RELEASE_NOTES, API_CONTRACTS and this log; explicit known-limitations and
  evidence boundaries, including that the 53-video 2026-12-04 result is historical and 20/30-minute runs were not done.
- **Phase 4 (following commit):** missing Week 06–08 reports, Sprint 3/4 reviews/retrospectives, Sprint 5 backlog,
  refreshed living backlog/burndown, reconciled deliverable registers and slide-by-slide Markdown blueprints
  (`presentations/source/`); no PPTX/Office binaries generated.
- **Phase 5 (final evidence commit):** fresh full verification on the final tree (backend, frontend build, engine,
  smoke, browser QA + visual preflight, Alembic, isolated auth probe, live-Gemini opt-in attempt), cleanup, secret/
  binary/UTF-8 scan, push branch, merge `main` and report CI/Dependabot status.

**Known limitations carried forward (not claimed fixed):** no mail transport — admin-generated single-use reset links
are handed over manually and self-service request is 501 by default; existing-user role changes/deactivation
(`USR-7`) deferred; full 53-video/20–30-minute GPU reruns and product-footage accuracy not done; rate limiter is
in-process and not distributed; `/api/v1` legacy compatibility still requires manager role under auth; no AWS/
managed deployment. The acceptance report and final response record exact final-tree verification and any skipped or
provider-dependent check honestly.

### Phase-5 final verification record (2026-12-19, final tree)

- **Backend:** ruff clean; full `pytest -q -p no:cacheprovider` **511 passed, 9 skipped in 190.71 s**; opt-in
  `VLM_RUN_LIVE_GEMINI=1 tests/test_prompt_refinement.py` **15 passed in 6.76 s** (4 live tests executed; they are
  skipped by default so offline CI stays deterministic). Alembic heads/current `a3d5c7e9b1f2`, check clean. Default
  `auto_create_schema` changed to **false** (only tests/smoke opt in) after the initial audit pass; backend rerun
  included the change.
- **Frontend:** **27 files / 323 tests** (2.33 s), `npm run build` TypeScript + **Vite 7.3.8** (1.08 s); lockfile
  upgraded from 7.3.7; `npm audit` 0 at upgrade.
- **Engine:** WSL2 `video_grounding/.venv` pytest **97 passed in 46.10 s** (torch 2.8.0+cu128, CUDA available).
- **Smoke:** `scripts/smoke_e2e.py` **26/26**; fresh evidence `docs/evidence/smoke-e2e-20261219-180758.json` +
  `audit-remediation-smoke-e2e-20261219.json`.
- **Browser QA / preflight:** `integration.cjs --beta` (27.0 s), `--review-integrity` (20.3 s), `--review-ux` (91.6 s),
  `session2-audit` (43.0 s, 15/15), `session3_preflight` (44.6 s, 14/14 checks, 25 screenshots, zero errors) all RC 0;
  clean UTF-8 evidence `docs/evidence/audit-remediation-browser-qa-20261219.txt`,
  `audit-remediation-preflight-20261219.json`, screenshots `eval_results/preflight_visual_qa_audit/`.
- **Isolated default probe:** `SECURITY_PROBE_OK` — `/projects` GET/POST, `/datasets`, `/admin/benchmarks`, `/system/media`,
  `/adapters`, `/auth/me` 401; docs/redoc/openapi 404; health 200 with `database: sqlite` and no path; VideoJev unavailable;
  no orphan tokens/paths exposed. Full log in `docs/evidence/audit-remediation-final-zero-regression.txt` and machine
  summary `docs/evidence/audit-remediation-verification-20261219.json`.
- **Cleanup:** `tmp/`, test temp trees, `backend/pytest-of-tonig`, scratch DBs and QA servers removed; live DB read-only
  verified unchanged at `a3d5c7e9b1f2` (integrity `ok`, FK 0, counts preserved).
- **Branch/merge/CI/Dependabot:** branch commits `778d5f3` (security), `e464e00` (hygiene), `7c0d5e3` (docs truth),
  `5b8b961` (course/blueprints), `af6e6e4` (fresh evidence + fail-closed `auto_create_schema=false`) pushed; merged
  `--no-ff` into `main` as **`1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e`**. On `1bdb47d`: Frontend CI run 50515724356
  **success**, Backend CI run 50515724354 **success**, Push on main/CodeQL run 50515723930 **success** (all three
  analysis languages). Dependabot #36 (GHSA-p4f5-76q4-ffq7, vite) **fixed** at 2026-12-19T17:12:47Z (not dismissed).
  A docs-only release-record commit with these links follows on `main`.
