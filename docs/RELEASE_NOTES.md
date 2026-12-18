# Release Notes

## Unreleased — session refresh and password reset in the web app

### Added

- **The session renews itself** (NFR-13). A request refused because the session expired renews the session
  through the server's grace period and is sent again, without reopening the page or losing a draft. An active user
  (click, key or wheel within 15 minutes) is renewed shortly before the 12 h expiry; an idle tab is left to expire.
  Tabs of the same browser share one renewal. The server checks a video upload's session only once its file has
  arrived, so an upload starting within an hour of expiry renews the session first, and a planned renewal waits for
  uploads in progress. If the server cannot be reached during a renewal (no answer, timeout, 429 or 5xx), the session
  is kept and **Authentication unavailable** offers **Try again** instead of signing out; any other refusal signs out.
- **Forgot password** asks for an email and gives the same answer whether or not it has an account (NFR-14).
  **`#/reset-password/<token>`** sets a new password from a reset link and signs the account out everywhere; a used or
  expired link says so and offers to request a new one. Links are not delivered yet (#99): see
  `VLM_AUTH_DEV_LOG_RESET_TOKENS` in the installation manual.

### Changed

- Invitation acceptance checks the same password rules as reset (8 to 200 characters).

### Known limitations

- If the answer to a successful renewal is lost (timeout), the old token is already revoked and the user must sign
  in again. A short reuse window for the old token on the server would fix it (#99).
- Over plain HTTP on another machine, tabs coordinate renewals without Web Locks (best effort; see the installation
  manual).

## Unreleased — Beta: member removal, server thumbnails, full candidate paging (2026-12-09)

### Added

- **Password reset and session refresh API** (USR-6, NFR-12/13): `POST /api/v1/auth/refresh` rotates the
  session token (24 h grace after expiry for Beta; the 2 h inactivity rule goes to the customer on Dec 18),
  and `POST /api/v1/auth/password-reset/request` + `/confirm` reset a password with a single-use token that
  burns all other open reset links and signs out every session. No mail transport yet, so reset is
  dev-only: the token is logged when VLM_AUTH_DEV_LOG_RESET_TOKENS is enabled, until a delivery channel exists (tracked in #99).
- **Remove** a member from the dataset page, after a confirmation (USR-3, USR-4). Administrators can remove anyone;
  Dataset Administrators can remove Annotators only, never themselves. The person's review decisions are kept.

### Changed

- Thumbnails come from `GET /api/v1/candidates/{id}/thumbnail` (a small JPEG made by the server) instead of
  downloading and decoding each preview clip. A candidate whose preview clip failed still gets a picture.
- The review screen and search page list **every** candidate, read in pages of 1,000 with `offset`. **Load more**
  is gone, and the limit of 1,000 accepted or rejected candidates per search no longer applies. If a later page
  fails, the pages already read stay available with **Retry**. A candidate added while the pages are read makes the
  client read the list again (three times at most, then a warning with **Retry**). Each read goes to the last page,
  and the screens then give only the number of candidates loaded ("3007 candidates loaded"), since the count from
  the first read is out of date. This also holds when a page fails after the list was seen to change. A new read
  that fails keeps the candidates already read.
- Removing an Administrator member says that they keep access, since Administrators open every dataset.
- The review list looks up each video's reviewer in a table built once per list change, instead of rescanning the
  whole list for every row.
- Dialogs keep keyboard focus inside while open: Tab and Shift+Tab cycle through their controls (also in Safari,
  which skips buttons by default), and focus moves to the dialog as soon as its buttons are disabled by a request in
  flight. A parent re-render no longer sends focus to the page behind and back. After a member or a video is
  removed, focus goes to the member e-mail field or the Videos heading instead of being lost with the row; Cancel
  and Escape still return it to the button that opened the dialog.
- While a deletion or creation started from a dialog is running (video deletion, member removal, new dataset,
  invitation), Cancel is disabled and neither Escape nor a click outside closes the dialog, so a running request
  never looks canceled. An invitation link is no longer lost by closing the dialog during its creation, and
  pressing Enter again in the name or e-mail field no longer creates a second dataset or invitation.
- A thumbnail whose row was canceled while its bytes were being converted no longer enters the screen's cache.

### Known limitations

- Password reset and session refresh are API-only so far (no UI); reset tokens are dev-only (logged when VLM_AUTH_DEV_LOG_RESET_TOKENS is enabled) until a delivery channel exists, tracked in #99.
- Pending invitations cannot be listed or revoked.
- A candidate **deleted** (with its video) while the pages are read can make one remaining row slip past the
  offset; the listing has no total to detect it. **Refresh** or reopening the screen lists it.
- Preview playback includes context around the candidate interval (REV-1 partial).

## Unreleased — Beta: dataset members, candidate thumbnails, large queues (2026-12-07)

### Added

- **Members** section on the dataset page: list, add by email, invite (USR-3, USR-4, USR-5). The invitation
  link is delivered by hand; there is no mail transport.
- **Candidate thumbnails** in the review list, with a time placeholder as fallback (REV-1, QA-002).

### Changed

- Searches with more than 1,000 candidates are read per review status, with a **Load more** action. If one of
  those requests fails, the first 1,000 stay available and the screen offers **Retry**.
- The Users page points to the dataset page for membership.

### Known limitations

- Memberships could only be removed through the API (fixed 2026-12-09).
- Password reset and session refresh are API-only so far (no UI); reset tokens are dev-only (logged when VLM_AUTH_DEV_LOG_RESET_TOKENS is enabled) until a delivery channel exists, tracked in #99.
- Thumbnails downloaded preview clips (replaced by the image route 2026-12-09).
- More than 1,000 accepted or rejected candidates in one search could not all be listed (fixed 2026-12-09).
- Preview playback includes context around the candidate interval (REV-1 partial).

## Unreleased — `feat/datasets-searches` (2026-11-26)

Development snapshot; not a course release. The dataset/search domain and session authentication are implemented
in the backend alongside the untouched project/action slice. The SPA is cut over to datasets, searches, review and
dataset-scoped exports (2026-12-08); since 2026-12-09 it also uses candidate paging, thumbnails and membership revocation.

### Fixed
- Security: export `labels.csv` prefixes text cells starting with `=`, `+`, `-`, `@` (including after leading tabs or carriage returns) with `'` against spreadsheet formula injection; `manifest.json` and `openlabel.json` keep the raw values.

### Added

- **Accounts and access** — `users`, `user_sessions`, `invitations`, global roles (`administrator`,
  `dataset_admin`, `annotator`), email/password sign-in, sign-out, lockout after repeated failures, and
  `VLM_AUTH_REQUIRED` enforcement (migration `d03f1c4ffd30`).
- **Datasets** — `datasets` and `dataset_memberships`; create/list/get, member list and add, and dataset-scoped
  video upload and listing (`POST/GET /api/v1/datasets/{id}/videos`).
- **Searches** — one free-text prompt run over a dataset, fanned out to one job per ready video
  (`searches`, `search_videos`; migrations `e5b9c3d7a2f1`, `c9f0d3a1b2e4`), aggregated status including
  `partial`, dataset-scoped listing with paging and a `status` filter, and search-level cancel / restart.
- **Idempotent search creation** — an optional `Idempotency-Key` header, stored uniquely on
  `searches.idempotency_key` (migration `f1a4b8c2d6e9`); the request is snapshotted in
  `searches.request_scope_json` (migration `b8d2e5a4c9f3`) so a replay is compared against what was asked for
  rather than against live rows, and a different request with the same key returns `409 IDEMPOTENCY_KEY_REUSED`
  with `details.mismatched_fields`.
- **Dataset authorization on the shared legacy routes** — `GET`/`DELETE /videos/{id}`,
  `GET /videos/{id}/stream`, `POST /videos/{id}/jobs`, the `/jobs` family and the `/candidates` family now resolve
  the owning dataset and answer `401` for anonymous callers, `404` for non-members and `403` for members who lack
  the required role, while project-owned rows keep their previous behaviour.

### Changed

- Job and `SearchVideo` writes are committed in **one transaction** on every path (success, failure, cancel,
  retry, reaper), so a crash can no longer leave a `succeeded` job next to a `running` video row; a per-tick
  `reconcile_search_state` sweep repairs rows written by older builds.
- Deleting a video settles the affected searches in the same transaction and removes the stored files only after
  that commit succeeds; `Video.jobs` now declares `passive_deletes=True`, so the database cascade removes the
  video's jobs (and their candidates) instead of nulling the foreign key and stranding a running job.
- A `SQLAlchemyError` inside a job now rolls back and fails the job cleanly instead of leaving it `running` behind
  a poisoned session (`PendingRollbackError`).

### Known limitations

- The project export ZIP contains `openlabel.json` (OpenLABEL 1.0.0, see DATASET_FORMAT.md). A dataset-scoped
  export exists since 2026-12-08 (`POST/GET /api/v1/datasets/{id}/exports`, covering every search of a dataset) and
  the SPA has an export screen for it; there is no per-search export scope.
- A dataset membership can now be revoked (`DELETE /api/v1/datasets/{id}/members/{user_id}`, 2026-12-08); the
  `PATCH` route in the target contract still does not exist, and the dataset page adds and removes members (2026-12-09).
- Candidate listings accept `limit`/`offset` and there is a per-candidate thumbnail route
  (`GET /api/v1/candidates/{id}/thumbnail`); the SPA uses both since 2026-12-09.
- Rerunning an existing search for newly uploaded videos is not implemented.
- Password reset has an API (2026-12-11) but no UI or mail transport; user deactivation is not implemented.
- Protected media playback still needs signed URLs (R-18): a browser `<video>` element cannot send a bearer token.
- The frontend no longer drives projects and action definitions: it creates datasets (name only), launches searches,
  reviews and exports by dataset. The legacy project/action routes remain in the API for the existing rows and for the
  `videojev` batch workflow, and old `#/projects/:id` links redirect to the dataset screens.

## Unreleased — `backend` branch (2026-11-16)

Development snapshot after v0.2.0-dev; not a course release.

### Added

- **`videojev` adapter** — runs the `video_grounding/` engine (VideoJev-4B) inside the worker
  ([ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md)). Opt-in with `VLM_VLM_ADAPTER=videojev` on a
  GPU worker; `mock` stays the default. Exhaustive: all events kept, zero events is success. Resumes from a per-job
  engine directory on retry; Gemini verify and engine clip cutting are always off.
- **Visual feature cache** for the `videojev` adapter: a later search on the same video skips decode + encode
  (38.6–45.5% less time for two matched video/prompt pairs on the 8 GB laptop). Stored per video under `data/storage/engine/features/`, removed when the
  video or project is deleted ([ARCHITECTURE.md](ARCHITECTURE.md#visual-feature-cache)).
- **Batch job endpoint** `POST /projects/{id}/actions/{action_id}/jobs` (one job per video).
- **Heartbeat lease** — crashed workers' jobs are requeued as `WORKER_LOST` (ADR-0001 amendment); running jobs can
  be cancelled.
- `scripts/smoke_videojev.py` for an end-to-end check on a GPU host.

### Changed

- Engine default `fusion.min_event_score` 0.9 to 0.5.
- Main accuracy benchmark is now `video_grounding/scripts/heldout_bench.py` (33 long YouCook2 and 20 ROAD videos, one
  scan job per video, 2026-11-22). The small composites are an earlier check.
- The benchmark scorer checks the selected video list and reports missing inputs or results before scoring.

### VideoGrounding validation

- On 2026-11-23, the real VideoJev web flow passed on a 52-second public cooking clip with an RTX 3070 Laptop GPU.
  The worker finished one search in about 51 seconds and returned one candidate. In the browser, the reviewer
  played the source and preview, saved the corrected 11–32 s interval and downloaded JSON and ZIP exports.
  Both exports retained the correction, and the ZIP recorded adapter provenance with `mock: false`.

### Known limitations

- Customer footage still needs validation.
- The earlier in-domain Charades-STA reference recorded recall 0.771 and R1@0.5 0.507 at the provisional
  `min_event_score` of 0.5. See the [evaluation report](../video_grounding/docs/EVALUATION.md).
- Held-out long videos (YouCook2 33 videos, ROAD 20, 2026-11-22, verify off): recall 0.86 cooking (95% CI 0.81–0.90)
  and 0.47 driving vs the 0.85 target; CCR 0.78 and 0.82 vs 0.85. Cooking recall meets the target only as a point
  estimate; the other three miss. Absent prompts still give 3.5 (cooking) and 8.4 (driving) candidates per prompt,
  against 5.9 and 9.2 for present prompts, so on driving the model barely tells them apart. Driving finds turns but
  misses lateral moves (0/24), overtakes (3/12) and most stops (35/100). `min_event_score` 0.5 was checked there, not
  re-tuned. The earlier small composites (2026-11-17, recall 0.573 pooled) are superseded.
- Speed reporting uses one video × one prompt per job, with model-loaded state and initial video-cache state
  recorded separately. Actual API/worker measurements and the tested code revisions are in
  [the single-prompt speed report](../video_grounding/docs/EVALUATION.md#speed-kpis).

## v0.2.0-dev — Sprint 2 vertical slice (2026-11-05)

**Not a course release.** Development snapshot for the Requirements & Design presentation and the
2026-11-15 MVP gate. No deployment package yet.

### Added

- **Projects and action definitions** — CRUD, unique action names, natural-language action text.
- **Video pipeline** — streamed upload with extension/content-type/container-signature checks, 2 GiB and
  1 s–4 h limits, ffmpeg probe (duration/resolution/fps), HTTP Range streaming, cascade delete of media.
- **Asynchronous processing** — DB-backed queue, separate worker process (`--once/--loop/--drain`), atomic
  claim, progress, structured error codes, retry with backoff, manual retry, queued cancellation,
  `Idempotency-Key`.
- **Candidates** — normalised model output, clamping with notes, proposal/preview boundary separation,
  real H.264/AAC preview clips with per-candidate error state, review queue filters.
- **Human review** — true/false positive annotations, optional corrected boundaries, notes and reviewer,
  delete-to-unreviewed semantics (no default negatives).
- **Dataset export** — asynchronous ZIP with `manifest.json` (schema 1.0), `labels.csv`, `README.txt` and
  clips; provenance including mock flag and source checksum; guards against empty/unreviewed exports.
- **API** — `/api/v1` with consistent error envelope, OpenAPI at `/api/docs`, optional bearer-token guard.
- **Quality** — 56 pytest tests, ruff-clean, Alembic migration verified on a fresh database, real ffmpeg
  smoke test 26/26 checks.
- **Course artifacts and documents** — calendar, deliverables register, guidelines checklist, requirements,
  design, architecture, API, schema, model evaluation, test plan, risk register, backlogs, burndown, manuals.

### Known limitations

- Candidate intervals come from the **mock adapter**; real VLM inference is not wired (Alpha gate).
- UI is in progress; browser flows not yet automatically tested.
- Only a 2-minute synthetic video has been processed; 10–30 minute real footage is untested.
- Single worker only; PostgreSQL path documented but unverified.
- No retention/purge scheduler, no stale-job reaper.
- Windows-only verification.

### Upgrade notes

Fresh database: run `alembic upgrade head`. There is no previous release to migrate from.

### Verification

See `docs/TEST_PLAN.md` §5 and `docs/evidence/smoke-e2e-20261105-170733.json`.
