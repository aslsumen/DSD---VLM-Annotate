# Database Schema — v1.2 target and current state

**Date:** 2026-11-12 · **Target:** PostgreSQL · **Current:** SQLite with Alembic migrations
**Implemented schema today:** 7 tables in `backend/app/models.py` (see §6).

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

## 1. Target entity–relationship model

```mermaid
erDiagram
    USER ||--o{ SESSION : has
    USER ||--o{ INVITATION : sends
    USER ||--o{ DATASET_ASSIGNMENT : receives
    USER ||--o{ SEARCH : launches
    USER ||--o{ EXPORT : creates
    DATASET ||--o{ VIDEO : contains
    DATASET ||--o{ SEARCH : has
    DATASET ||--o{ DATASET_ASSIGNMENT : scopes
    DATASET ||--o{ EXPORT : produces
    SEARCH ||--o{ CANDIDATE : proposes
    VIDEO ||--o{ CANDIDATE : contains
    MODEL_CONFIG ||--o{ SEARCH : configures
    CANDIDATE ||--o| ANNOTATION : reviewed_as
```

> The review decision may live directly on `Candidate` (as in the team's v1.1 design: `review_status`,
> `reviewer_id`, `reviewed_at`, final times) or in a separate `Annotation` row. The team design uses candidate
> fields; the current implementation uses a separate annotation row. Pick one in Sprint 3; this document shows
> candidate fields for compatibility with v1.1.

## 2. Target tables

### 2.1 `users`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| email | text | **unique**, not null, lower-cased |
| full_name | text | not null |
| organization | text | nullable |
| password_hash | text | not null (PBKDF2-HMAC-SHA256, 260,000 iterations, per-user salt; `backend/app/security.py`) |
| role | enum | `administrator`, `annotator`, `dataset_admin`; **global** |
| status | enum | `active`, `deactivated` (USR-7) |
| failed_login_count | int | Number of failures in the window at the last update, initially 0 |
| first_failed_login_at | timestamptz | Oldest retained failure, nullable |
| additional_failed_login_times | JSON | Remaining failure timestamps in UTC (ISO 8601), nullable |
| locked_until | timestamptz | nullable (NFR-14) |
| created_at, updated_at | timestamptz | not null |

### 2.2 `invitations`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| email | text | not null |
| role | enum | as `users.role` |
| invited_by | uuid | FK users(id) |
| token_hash | text | **unique**, not null; single-use |
| expires_at | timestamptz | not null; **48 h** (NFR-11) |
| used_at | timestamptz | nullable |
| dataset_ids | uuid[] | optional initial assignment |

### 2.3 `sessions`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| user_id | uuid | FK users, CASCADE |
| refresh_token_hash | text | unique, not null |
| last_activity_at | timestamptz | not null (2 h inactivity, NFR-13) |
| expires_at | timestamptz | not null |
| revoked_at | timestamptz | nullable (NFR-12) |

### 2.4 `datasets`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| name | text | not null |
| use_case | text | not null |
| created_by | uuid | FK users |
| created_at | timestamptz | not null |

### 2.5 `dataset_assignments`

| Column | Type | Constraints |
|---|---|---|
| user_id | uuid | FK users, CASCADE |
| dataset_id | uuid | FK datasets, CASCADE |
| assigned_by | uuid | FK users |
| assigned_at | timestamptz | not null |
| — | — | **PK (user_id, dataset_id)** |

> **Note (2026-11-26).** §2.4 and §2.5 are the *design* schema from Design Description v1.1/v1.2 and are already
> behind the code in two ways: Design v1.2 §4.3 drops `use_case`, so a dataset is created with a name only; and the
> implemented membership table is `dataset_memberships` (surrogate `id`, unique `(dataset_id, user_id)`, no
> `assigned_by`/`assigned_at`), not `dataset_assignments`. §6 lists what actually exists.

### 2.6 `videos`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| dataset_id | uuid | FK datasets, CASCADE, indexed |
| file_name | text | not null (metadata only) |
| storage_key | text | **unique**, not null (generated) |
| checksum_sha256 | text | not null |
| duration_s | numeric | not null after probe |
| resolution | text | e.g. `1920x1080` |
| frame_count | integer | nullable; set only for frame-accurate videos (exact frame index, see ARCHITECTURE §5.2.1); `fps` is then exact |
| status | enum | `uploaded`, `ready`, `failed` |
| summary | text | nullable; EXP-3 (non-MVP) |
| tags | text[] | default `{}`; EXP-3 |
| created_at | timestamptz | not null |

### 2.7 `searches`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| dataset_id | uuid | FK datasets, CASCADE, indexed |
| prompt | text | not null |
| model_config_id | uuid | FK model_configs |
| status | enum | `queued`, `running`, `done`, `failed` (indexed with dataset_id) |
| created_by | uuid | FK users |
| created_at, finished_at | timestamptz | |
| error_message | text | nullable |
| progress | numeric | 0..1 |

### 2.8 `model_configs`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| provider_type | enum | `api`, `self_hosted` |
| model_name | text | e.g. `gemini-2.5-flash`, `videojev-4b` |
| revision | text | pinned model revision/hash |
| frame_rate | numeric | sampling rate |
| resolution | int | max frame size |
| parameters | jsonb | prompt template version, thresholds |

### 2.9 `candidates`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| search_id | uuid | FK searches, CASCADE, indexed |
| video_id | uuid | FK videos, CASCADE |
| engine_event_id | text | stable hash; unique per (search_id, engine_event_id) |
| original_start_s, original_end_s | numeric | raw model output, never overwritten |
| start_s, end_s | numeric | final times; `CHECK 0 ≤ start_s < end_s` |
| confidence | numeric | sorting only, not calibrated |
| preview_key | text | object-storage key |
| review_status | enum | `pending`, `accepted`, `rejected` |
| reviewer_id | uuid | FK users, nullable |
| reviewed_at | timestamptz | nullable |
| needs_review | boolean | from ENG-6 |
| review_reasons | text[] | e.g. `touches_video_start`, `sparse_sampling_boundary` |
| created_at | timestamptz | not null |

Index: `(search_id, review_status)` for the review list; `(video_id)`.

### 2.10 `exports`

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| dataset_id | uuid | FK datasets, CASCADE |
| search_id | uuid | FK searches, nullable |
| status | enum | `queued`, `running`, `done`, `failed` |
| include_rejected | boolean | default false |
| storage_key | text | nullable until done |
| item_count | int | default 0 |
| created_by | uuid | FK users |
| created_at, finished_at | timestamptz | |
| error_message | text | nullable |

## 3. Enumerations

| Enum | Values |
|---|---|
| role | administrator, annotator, dataset_admin |
| user status | active, deactivated |
| video status | uploaded, ready, failed |
| search status | queued, running, done, **partial**, failed (as implemented — `partial` means some videos finished and some failed) |
| export status | queued, running, done, failed |
| review status | pending, accepted, rejected |
| provider type | api, self_hosted |

## 4. Constraints and indexes

- Unique: `users.email`, `invitations.token_hash`, `sessions.refresh_token_hash`, `videos.storage_key`.
- Composite PK: `dataset_memberships(user_id, dataset_id)` (the design draft said `dataset_assignments`; the
  implemented table has a surrogate `id` plus a unique `(dataset_id, user_id)` instead).
- Checks: candidate `start_s < end_s`, `0 ≤ start_s`, `duration_s > 0`, `progress BETWEEN 0 AND 1`.
- Indexes: `videos(dataset_id)`, `searches(dataset_id, status)`, `candidates(search_id, review_status)`,
  `candidates(video_id)`, `exports(dataset_id, created_at)`.
- Cascades: deleting a dataset deletes videos/searches/candidates/memberships/exports; users are deactivated,
  never deleted (review history preserved).
- **As implemented (see §6 for the authoritative list):** unique `videos.storage_key`, `users.email`,
  `invitations.token_hash`, `user_sessions.token_hash`, `dataset_memberships(dataset_id, user_id)`,
  `searches.idempotency_key`, `search_videos(search_id, video_id)`; indexes `ix_searches_dataset_status`,
  `ix_jobs_claim(status, available_at)`, `ix_search_videos_search_id`, `ix_search_videos_video_id`,
  `ix_candidates_search_id`, `ix_videos_dataset_id`. Deleting a *video* also deletes its `processing_jobs` rows
  (`Video.jobs` declares `passive_deletes`), which takes their candidates with them.

## 5. Migration path from the current schema

| Current table | Target |
|---|---|
| projects | datasets (+ created_by; `use_case` was **dropped** in Design v1.2 §4.3 — a dataset is named only) |
| action_definitions | searches (prompt per search) |
| videos | videos (dataset_id, storage_key, checksum kept) |
| processing_jobs | removed as a user-facing concept; job state moves into `searches` + internal job journal; Celery/queue replaces the DB queue if adopted |
| candidates | candidates (+ engine_event_id, flags, reviewer fields, final/raw times) |
| annotations | merged into candidates (`review_status`, reviewer, times) or retained as an audit table |
| dataset_exports | exports (JSON artifact instead of ZIP manifest) |
| — | new: users, invitations, sessions, dataset_memberships (not `dataset_assignments`), model_configs |

Alembic migrations must be additive first (create new tables), then a data migration for existing rows, then
drop the old tables. No destructive migration before the team agrees.

## 6. Current implemented schema (verified 2026-12-08)

SQLite `data/vlm_annotate.db`, migrations `0001_initial_schema.py`, `d03f1c4ffd30_auth_and_datasets.py`,
`e5b9c3d7a2f1_search_and_search_video.py`, `c9f0d3a1b2e4_nullable_processing_job_project.py`,
`f1a4b8c2d6e9_search_idempotency_key.py`, `b8d2e5a4c9f3_search_request_scope.py`,
`c4f7a1e9b2d5_pending_storage_deletions.py`, `a7e3d1c5b9f2_dataset_scoped_exports.py`,
`d8f2b6c1a9e4_job_diagnostics.py`, `e7c1a4d9b2f6_annotation_reviewer_user.py` and
`f3c8b1a6d4e2_review_owner_fk_and_version.py`:

| Table | Purpose |
|---|---|
| projects | project container (≈ dataset) |
| action_definitions | natural-language prompt per project |
| videos | uploaded source, storage key, checksum, duration, resolution, status; `project_id` now nullable, `dataset_id` nullable FK |
| processing_jobs | DB queue + provenance (`queued/running/succeeded/failed/canceled`, attempts, idempotency); `project_id` now nullable for dataset searches; `diagnostics_json` stores provider/adapter/worker boundary counts and token usage; `stages_json` (nullable Text JSON, bounded fixed shape) stores the per-stage progress of the current attempt: live stage plus per-stage duration summary, kept after the job ends. The live part is folded into the summary as `interrupted` on requeue, retry, cancel and worker loss |
| candidates | proposal, preview, clip status and score. `search_id` is a nullable FK. `job_id` tracks ownership. Migration `d7b1a5c9e342` adds `proposal_job_id`, `proposal_adapter_name` and `proposal_adapter_version` as a snapshot of the prediction's origin for exports. |
| annotations | human decision (`true_positive`/`false_positive`), corrections, reviewer, note |
| dataset_exports | async ZIP exports, scoped to **either** a legacy project (`project_id`) **or** a dataset (`dataset_id`, all of its searches); `ck_export_exactly_one_scope` enforces exactly one |
| users | global role (`administrator`/`dataset_admin`/`annotator`), password hash, lockout state |
| invitations | single-use email invitation; only the token hash is stored |
| user_sessions | opaque bearer session; token hash, expiry and revocation |
| datasets | dataset container for the Sprint 3 access model |
| dataset_memberships | which user may see/annotate a dataset (roles stay global) |
| searches | one free-text prompt run over a dataset; `status` (`queued`/`running`/`done`/`partial`/`failed`), auto `title`, optional unique `idempotency_key`, and `request_scope_json` — the canonical snapshot of the request (prompt, params, adapter, requested video ids) that an `Idempotency-Key` replay is compared against |
| search_videos | one row per (search, video): `search_id`, `video_id`, nullable `job_id -> processing_jobs.id`, per-video `status` |
| pending_deletions | durable storage-cleanup queue: `storage_key` (+ `is_tree`), `reason`, `attempts`, `last_error`; written in the same transaction as the row delete, drained by the worker sweep |

Migrations `0002` (`d03f1c4ffd30`) and `0003` (`e5b9c3d7a2f1`) were verified on a fresh SQLite file with
`alembic upgrade head` and `alembic check` (no pending operations); the API was exercised against that migrated
schema without `create_all` (bootstrap → login → create dataset). **15 tables total**, migration head is
`f3c8b1a6d4e2` (migration `0006`/`b8d2e5a4c9f3` adds `searches.request_scope_json`, a NOT NULL `Text` column whose
server default is `{}` so existing rows keep working; migration `0007`/`c4f7a1e9b2d5` adds `pending_deletions`, the
durable storage-cleanup queue; migration `0008`/`a7e3d1c5b9f2` makes `dataset_exports.project_id` nullable,
adds `dataset_exports.dataset_id` and the `ck_export_exactly_one_scope` check constraint; migration
`0009`/`d8f2b6c1a9e4` adds `processing_jobs.diagnostics_json` for candidate-boundary telemetry; migration
`0010`/`e7c1a4d9b2f6` adds `annotations.reviewer_user_id` (the review owner, indexed); migration
`0011`/`f3c8b1a6d4e2` attaches the `users.id` foreign key, widens `annotations.reviewer` to 200 characters and
adds `candidates.review_version`; migration `a3d5c7e9b1f2` adds `processing_jobs.stages_json`; run
`alembic upgrade head` to apply them). The schema is
portable to PostgreSQL but has not been tested there (R-09).

`search_videos` is the join that replaced the "one job per video" view: a `Search` aggregates the status of its
`SearchVideo` rows, while each row keeps pointing at the underlying `processing_jobs` job that the worker executes.
Automated tests for this layer live in `backend/tests/test_searches.py` (**65 tests as of 2026-12-08**: fan-out,
status aggregation, role + dataset scoping, dataset search listing, `Idempotency-Key` replay and request scope,
job-lifecycle sync on cancel / reaper / retry / video delete, concurrent completion, concurrent search restart,
the job / `SearchVideo` / `Search` consistency tests with the `reconcile_search_state` sweep — including the
conditional repaint and the stale terminal parent — video-deletion atomicity and the job cascade,
a preflight adapter failure that must not resurrect a canceled job, candidate paging without gaps or duplicates,
and search-level cancel / restart). The
durable-cleanup queue (`pending_deletions`) is covered by
`backend/tests/test_storage_gc.py` (13 tests: an interrupted delete after the commit, the worker sweep, a
post-delete preview clip, the grace period, engine directories kept by ownership rather than age, and a rolled-back
delete; extended 2026-12-08 with the sweep's in-use checks). The migration head `f3c8b1a6d4e2` is covered
by the suite only indirectly — the fixtures build the schema with `Base.metadata.create_all` — so applying it to a
database that predates it remains an explicit `alembic upgrade head`.


## 2026-12-18 update — independent annotations, clocks and session activity

- `annotations`: unique key is now `(candidate_id, reviewer_user_id)` (`uq_annotation_candidate_reviewer`); `review_version` per row. Existing rows are preserved; `reviewer_user_id IS NULL` remains the anonymous/development row.
- `annotation_clocks`: `(candidate_id, reviewer_user_id, review_version)` monotonic per-pair counter, preserved across clear/recreate so stale `If-Match` validators cannot alias a new decision. `candidates.review_version` remains a legacy column and is no longer the review validator.
- `user_sessions.last_activity_at`: backfilled from `last_seen_at`; authenticated requests update it on a throttled interval. A session idle beyond `VLM_SESSION_INACTIVITY_TIMEOUT_SECONDS` (default 7200) is revoked on the next request with 401 `SESSION_INACTIVITY_EXPIRED`.
- Search `reviewed_total` and candidate `review_state`/filters are caller-scoped. Exports consolidate the latest annotation per candidate by `reviewed_at` and include `annotation_count` with no reviewer PII.

## 2026-12-23 update — sliding sign-in window (NFR-14)

Each failed sign-in outside a lock removes failures at least `VLM_AUTH_FAILED_LOGIN_WINDOW_MINUTES` old
(default 15) and records the new attempt. All unexpired failures stay in one ordered history, including
identical ones and, after the clock moves back, future ones. A future failure counts only when the clock
reaches it. For a threshold of N, the history holds fewer than N timestamps while the clock runs forward. It never
holds more than 10 × N (50 by default): one more failure locks the account, so none is silently forgotten.

A lock clears the history and sets `locked_until`. A successful sign-in, password reset or
reactivation also clears the history. Attempts during a lock leave it unchanged.

An unreadable `first_failed_login_at` or `additional_failed_login_times` value does not prevent the account
from loading. When counting a failure, the server logs a warning and ignores damaged entries. Valid
timestamps and active locks still apply. The next counted failure, successful sign-in, password reset or
reactivation rewrites the history, repairing it.

Migration `c5e8a2d4f6b1` adds the first timestamp after `f3b86d0c7e15`. Migration `a6d9c3e71b42` adds
the remaining timestamps and drops undated failures from the count. Both preserve existing locks. Each one runs in
a single transaction on SQLite too, so an interrupted upgrade or downgrade changes nothing and can be run again.

## 2026-12-22 update — rejected candidates in exports are optional (EXP-2)

- Migration `f4c7a2e9d1b6_export_include_rejected` (after `d7b1a5c9e342`) adds `dataset_exports.include_rejected`
  (boolean, not null, server default false) with a plain `ADD COLUMN`, so the table keeps AUTOINCREMENT. Existing
  rows are set to `true`: every export built before this revision contained the rejected candidates.

## 2026-12-22 update — IDs are never reused

- Every table declares `sqlite_autoincrement`, so SQLite never hands a deleted row's ID to a new row (PostgreSQL
  sequences never do). Migration `b7f3e1a9c5d2_sqlite_never_reuse_ids` (after `a3d5c7e9b1f2`) rebuilds existing
  SQLite tables from their stored definitions in one transaction, keeping rows, indexes and constraints, and reserves
  job, video and candidate IDs still named by `pending_deletions`. It requires SQLite foreign keys off (Alembic's
  default); its downgrade keeps AUTOINCREMENT.

## 2026-12-18 Phase 4 update — staged progress, batch timing and export formats

- Migration `a3d5c7e9b1f2_job_stages` adds nullable `processing_jobs.stages_json`; it is chained after
  `b9e4d2c6a7f1` on this branch. Old rows stay NULL and expose `stages: null`.
- Search batch timing (`started_at`, `elapsed_seconds`) is derived from `processing_jobs.started_at` /
  `finished_at`; no new search columns are required.
- `dataset_exports.format` now accepts `zip`, `openlabel`, `activitynet`, `thumos` (stored in the existing
  non-native enum/varchar column). Existing `zip` rows remain the OpenLABEL bundle.

## 2026-12-22 update — email outbox

- Migration `c6e2a8f4b1d3_email_outbox` (after `b7f3e1a9c5d2`) adds `email_outbox`: `id` (AUTOINCREMENT), `kind`
  (`invitation`, `password_reset`), `recipient`, `subject`, `body_text`, `body_html`, `status` (`pending`,
  `sending`, `failed`), `attempts`, `next_attempt_at`, `expires_at`, `last_error`, `created_at`, `updated_at`; index
  `ix_email_outbox_due (status, next_attempt_at)`. Migration `d81f4b52a7ce` adds nullable `token_hash` to match
  the invitation or reset record. It recovers existing hashes from unambiguous links, marks unidentifiable
  messages as failed and removes links from legacy subjects.
- Accepting an invitation or revoking reset links removes outstanding messages in the same transaction.
  The worker checks the matching record, account, recipient and expiry before delivery. Only the worker
  holding the current attempt number may reschedule, fail or remove a claimed row.
- A row is written in the same transaction as the invitation or reset token it announces, and only while
  `VLM_EMAIL_BACKEND` is set. The worker deletes it once delivered. A row given up (expired link, refused recipient,
  attempts exhausted) keeps its metadata and `last_error` but loses both bodies and the token hash.
- Migration `e92bc34a1f08` replaces legacy provider messages in `last_error` with a generic diagnostic.
  It preserves reservation times, retry dates and all queue states. Downgrading cannot restore the original
  messages. New failures store a predefined diagnostic and, when available, a numeric SMTP error code.
- Migration `f3b86d0c7e15` adds nullable `transport_started_at`, set in the transaction that rechecks the
  reservation and the link just before the sender runs, and cleared by the next claim. A `sending` row not renewed
  for 10 minutes returns to `pending` if it is null; otherwise the row becomes `failed`, because the mail server may
  already have the message. The upgrade marks all pre-existing `sending` rows as `failed` with an unknown
  delivery outcome and erases their bodies and token hashes. It preserves `pending` rows.
  The migrations that change the `email_outbox` schema run in one transaction on SQLite too.
