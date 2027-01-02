# Release Notes

## Unreleased — Post-Beta RC audit remediation (2026-12-19)

The release candidate on `main` (branch `fix/audit-remediation` merged after the Session-3 merge `1896816`) closes the
independent audit findings and prepares the remaining course deliverables as Markdown. It is a **self-hosted/local
MVP**: no managed cloud deployment, bundled mail server or full Verifier workflow is included.

### Searches: no duplicate candidates after a retry (#151, 2026-12-24)

- Cancelling a search while its preview clips were being cut, then retrying it, listed the same predictions twice. The
  retry now replaces the unreviewed candidates of the interrupted attempt and removes their clips.
- Reviewed candidates are kept with their decisions, including when a job restarts under the same ID. Before, such a
  restart deleted them. If the new attempt no longer predicts a reviewed candidate, it stays in the list.
- Stop the API and workers before upgrading. `scripts/vlm.sh start` applies migrations automatically. For a
  manual launch, run `alembic upgrade head` from `backend/` before restarting the services. Migration
  `d7b1a5c9e342` records the originating job and adapter from each candidate's current job. It cannot reconstruct
  provenance already overwritten by an earlier deployment.
- The worker cleans up existing duplicates. If reviewers decided on both copies, both stay. Exact matches keep the
  current prediction's score and model notes. The worker checks preview files before discarding duplicates
  and regenerates missing or empty previews on retry. Cancellation or terminal failure marks outstanding
  previews as failed. An error during candidate replacement rolls back the partial results and rank changes.

### Email delivery (USR-5, USR-6, 2026-12-22)

- The app can now **email invitations and password-reset links** through the deploying organisation's own mail
  server (SMTP: Microsoft 365, Google Workspace, Amazon SES, Postfix...). It ships no mail server. Email is **off by
  default** (`VLM_EMAIL_BACKEND=disabled`), and nothing changes until it is configured (INSTALLATION_MANUAL §5.3).
- With email on, the invitation dialog confirms queuing and still shows the link once
  as a fallback. **Forgot password?** becomes a form: people receive a 30-minute single-use link. The answer is
  the same for unknown addresses and is sent before the account is looked up, so its timing reveals nothing (#99).
- Requests never wait for the mail server: emails are queued in the new `email_outbox` table (migration
  `c6e2a8f4b1d3`) and sent by the worker, with retries and backoff. Migration `d81f4b52a7ce` associates each
  message with its link so the worker can skip expired or revoked links. Migration `e92bc34a1f08`
  permanently removes raw provider errors from the queue. See INSTALLATION_MANUAL §5.3.
- Operators check their settings with `python -m app.cli send-test-email --to ...` and the queue with
  `python -m app.cli email-status`. Administrators also have an **Email** page (`#/email`): the settings in
  read-only form, queue counts and recent failures from one snapshot, warnings for overdue or stuck deliveries,
  a sender test and confirmation before clearing given-up emails. `GET /api/v1/health` reports `email_delivery`. Wording and branding can be
  changed with `VLM_EMAIL_TEMPLATE_DIR`; an HTTP mail API can be plugged in as a custom sender class.
- Incomplete settings stop the API and the worker at startup with a message naming the missing variable.
  Settings validation hides input values, and database errors hide SQL parameters containing email bodies.
- Custom invitation and password-reset templates must include `$link` in each text and HTML body.
  Reset emails now show the UTC expiry time (`$expires`). Existing templates can still use `$lifetime`.
- A failed SMTP `QUIT` after the relay accepts a message no longer triggers another delivery.
- Custom senders must complete delivery synchronously. A coroutine or a generator counts as a failed attempt.
  An unfinished `Future` or `Task`, or a cancelled send, may already have delivered the email: it is given up
  with an unknown outcome, and the worker continues with the next one. SMTP configuration rejects blank hosts and incomplete login credentials.
- The invitation dialog displays the server's expiry date. Test emails explain that queued
  invitations and password resets require a running worker.
- Just before sending, the worker checks again that it still holds the email and that the link works, then
  records the start of the send (migration `f3b86d0c7e15`). No other worker sends the email after that. If the
  worker stops or hangs mid-send, the email is given up with an unknown outcome instead of being sent twice.
  An interrupted attempt counts toward `VLM_EMAIL_MAX_ATTEMPTS`. Stopping the worker finishes the current email
  and leaves the others queued. The log counts the sends that never returned.
- An interrupted email migration on SQLite leaves the database unchanged and can be run again.
- `VLM_PUBLIC_URL` is fully checked at startup (host, port 1–65535, path), with IPv6
  addresses and path prefixes supported. A prefixed deployment must also route `/assets/*` and
  `/api/v1/*` at the origin root (INSTALLATION_MANUAL §5.3).

### Sign-in lockout no longer reveals which accounts exist (NFR-14, AT-09, 2026-12-23)

- A locked account used to answer `429 ACCOUNT_LOCKED` while an unknown email always answered `401`, so six
  wrong attempts showed whether an account existed. A locked account now gets the same `401 INVALID_CREDENTIALS`
  as an unknown email or a wrong password, with the same body, after the same password check. The
  `ACCOUNT_LOCKED` code is gone. Attempts during the block are not counted, so they cannot extend it.
- The sign-in page explains that repeated failures can temporarily block sign-in. The message applies even
  when administrators change the thresholds.
- By default, **5 failures in a sliding 15-minute window block sign-in for 15 minutes**. Each failure expires
  independently when it reaches the configured window length. All three settings must be positive integers:
  at most 100 failures and 10080 minutes (7 days). **A larger value now stops the server at startup.**
- After a backward clock correction, the server keeps every future failure. Each one counts only once the clock
  reaches it. An account with more than 10 times the allowed failures in its history is locked.
- Sign-in waits up to 5 seconds per database lock. A timeout rolls back the entire attempt, including any
  changes to failure history. SQLite returns `503 SIGN_IN_BUSY` for every email. PostgreSQL returns the
  neutral `401 INVALID_CREDENTIALS` even if the timeout occurs while writing the history or session.
- A damaged first timestamp or list of failures no longer blocks sign-in or the users list. The next
  successful sign-in or counted failure repairs the history.
- Run `alembic upgrade head` from `backend/`. Migrations `c5e8a2d4f6b1` and `a6d9c3e71b42` preserve active locks.
  The upgrade keeps the first failure if its timestamp is known and discards undated failures. If it is
  interrupted, the database is unchanged and the command can be run again. To generate a SQL script for
  these two migrations, run `alembic upgrade f3b86d0c7e15:a6d9c3e71b42 --sql`.

### Exports: rejected candidates are optional (EXP-2, 2026-12-22)

- As decided by the Product Owner, an export now holds the **accepted candidates only by default**. The new
  **Include rejected candidates as negatives** checkbox adds the rejected ones with `label_polarity: "negative"` and
  their clips; **Include unreviewed candidates** is unchanged. The export list says which exports hold them.
- API: `POST /api/v1/datasets/{id}/exports` takes `include_rejected` (default `false`); exports report it, and so
  does `manifest.json` (README.txt says whether rejected candidates are included). **API clients that need the
  negatives must now send `include_rejected: true`.** An export that would be empty because every reviewed
  candidate was rejected answers `409 NO_ACCEPTED_CANDIDATES`, even when `include_unreviewed` is set.
  Concurrent identical requests share a pending export. If reviews change before processing and no
  candidates qualify, the export fails with an explanation and no empty ZIP is published.
- **Database migration `f4c7a2e9d1b6` (run `alembic upgrade head`):** adds `dataset_exports.include_rejected`;
  exports built earlier are marked as including the rejected candidates, which they did.

### Datasets: search by name and deletion (2026-12-21)

- The datasets list has a **Search datasets by name** box (case and accents ignored, every word must match).
- `DELETE /api/v1/datasets/{id}` (Administrator or Dataset Administrator with access) deletes a dataset with its
  videos, searches, candidates, preview clips, review decisions, exports and memberships; the stored files are queued
  for removal in the same transaction. It answers `409 DATASET_BUSY` while a search, a video job or an export is
  queued or running. The dataset page asks for the name and sends the selected dataset’s `deletion_etag` in
  `If-Match`. API clients must supply this header. Missing and stale tags return 428 and 412 respectively.
  The browser asks for a fresh confirmation if video or search counts change. The worker reserves cleanup
  capacity for retries and recovers abandoned export archives. A search cancellation that loses its dataset
  returns `404` even if deletion happens just after the final job settles.
- **Database migration `b7f3e1a9c5d2` (SQLite only, run `alembic upgrade head`):** every table becomes
  `AUTOINCREMENT`, so a deleted dataset's video, job, search, candidate, decision and membership IDs are never
  handed to new rows. Stale requests then answer `404` instead of changing the replacement, and deferred file cleanup
  always removes the old engine and feature-cache directories. The migration rebuilds each table from its own
  definition and keeps every row, index and constraint; IDs still named by the cleanup queue are reserved. It must
  run with SQLite foreign keys off, as Alembic does by default. PostgreSQL is unchanged.
- Names can be filtered while `GET /api/v1/datasets/stats` loads counts for all accessible cards.

### Account management (USR-7, 2026-12-21)

- Administrators can now **change the global role** of an account and **deactivate or reactivate** it from the Users
  page (`PATCH /api/v1/auth/users/{id}`, Administrator only). Deactivation revokes every open session and reset link
  at once; sign-in then answers `403 ACCOUNT_DISABLED` ("This account has been deactivated…"). A role change applies
  on the person's next request; an already-open workspace shows it within about 30 seconds. A deactivated account
  inside a lockout window still gets the neutral sign-in failure first; reactivation clears the lockout. Dataset memberships and review decisions are kept. An Administrator cannot change
  their own account (`409 CANNOT_CHANGE_OWN_ACCOUNT`) and the last active Administrator cannot be demoted or
  deactivated (`409 LAST_ADMINISTRATOR`). No database migration is needed (`users.is_active` already existed).
- Dataset Administrators can now **see the Users list**, read-only and limited to Dataset Administrators and
  Annotators (`GET /api/v1/auth/users`); Administrator accounts are not listed to them. Annotators still get `403` and
  have no Users page.

### Search extension (DS-7 / PB-52, 2026-12-21)

- An existing search can now run on the videos uploaded to its dataset after it: `POST
  /api/v1/datasets/{id}/searches/{search_id}/extend` (Administrator or Dataset Administrator) queues each new ready
  video with the search's prompt, model and parameters, and the search page shows **Run on N new videos**. Processed
  videos are not run again; `409 SEARCH_UP_TO_DATE` when nothing is new. `SearchDetailOut` gains `new_videos`. No
  database migration.
- Older searches only accept later uploads. If the previous jobs do not identify a single model and configuration,
  extension returns `409 SEARCH_CONFIGURATION_UNAVAILABLE`. The user can start a new search instead.

### Search acceptance polish (#120, 2026-12-22)

- Videos can be uploaded as `.mp4`, `.mov`, `.m4v`, `.webm` or `.mkv`; `.mkv` files that Chrome reports as
  `video/matroska` are now accepted.
- Gemini requests that hit a rate limit (authoritative HTTP `429`, or text-only rate-limit fallback when no status
  code is present) wait for the time the provider asks for (structured `retryDelay` preferred over free-text hints, at
  most 90 s) and try again, up to three times per batch. Canceling still works during the wait. Permanent 4xx errors
  (such as `400`/`401`/`403`/`404`) fail at once without retries.
- Search pages show short model names, `Canceling…` / `Retrying…` while an action runs, elapsed time across the
  current jobs (including idle time; earlier attempts replaced by manual retry are excluded), and visible warnings on
  succeeded jobs with partial preview clip extraction (`CLIP_EXTRACTION_PARTIAL`). The oversized Mock banner was
  replaced by a concise one-line disclosure on New Search and Search Progress.
- The Export page no longer slides sideways on phones.

### Dataset Administrators invite peers (2026-12-21)

- A Dataset Administrator can now invite and add **Dataset Administrators** as well as Annotators (USR-4, CE-2), so a
  dataset can be shared without waiting for the global Administrator. Inviting or adding an **Administrator** stays
  Administrator-only (`403 FORBIDDEN`). Removal is unchanged: a Dataset Administrator removes Annotators only, never
  themselves or a peer, because dataset access is by membership alone and a peer must not lock the creator out.

### Security and configuration (breaking for explicitly open development scripts)

- **Sign-in is fail-closed by default.** `Settings.auth_required` defaults `true`; `.env.example` sets
  `VLM_AUTH_REQUIRED=true`, `VLM_AUTO_CREATE_SCHEMA=false`, `VLM_EXPOSE_API_DOCS=false`, `VLM_RATE_LIMIT_ENABLED=true`
  and empty `VLM_API_TOKEN`. `scripts/vlm.ps1`/`vlm.sh` enforce auth-required and Alembic authority, print the active
  mode, and provide explicit `-OpenLocal` / `--open-local` (or `VLM_AUTH_REQUIRED=false`) for local synthetic-admin
  development only. The old anonymous default is gone.
- **Legacy project API closed under auth-required.** `/api/v1/projects*`, `/actions/*`, project uploads/exports and
  project-owned `/videos`, `/jobs`, `/candidates` now require a signed-in Administrator or Dataset Administrator
  (anonymous **401**, Annotator **403**). Signed-in dataset annotators keep their membership-based access to dataset
  resources; media-cookie playback for signed-in users is preserved. Static `VLM_API_TOKEN`, when explicitly set, is an
  API-only administrator, not a session.
- **Metadata/docs hardening.** `/api/v1/health` remains public and returns only the database dialect; `/adapters` and
  `/system/media` require auth and never expose local binary paths; `/api/docs`, `/api/redoc` and
  `/api/openapi.json` return 404 under auth-required unless `VLM_EXPOSE_API_DOCS=true`; baseline security headers
  (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`) are sent on every response.
- **Abuse/cost controls.** In-process sliding-window limiter (default 10/min per client+route; configurable) on login,
  reset request, reset confirm and prompt refinement → `429 RATE_LIMITED` with `Retry-After`. It is not distributed.
- **Password-reset delivery gap made explicit.** With no mail transport, `POST /auth/password-reset/request` now returns
  **501 `EMAIL_DELIVERY_UNAVAILABLE`** and creates no undeliverable token by default. Administrators generate
  single-use links from **Users → Reset password** (30 min, shown once, revokes sessions); `VLM_AUTH_DEV_LOG_RESET_TOKENS=true`
  remains an explicit local-development-only opt-in for logged dev tokens.
- **Honest VideoJev availability.** `VideoJevAdapter.is_available()` requires `video_grounding` + `torch` importable in
  the running worker and an existing config; the Windows root `.venv` now reports `available: false` /
  `videojev-4b-unavailable` instead of advertising an engine it cannot run. The WSL2 GPU launch recipe is documented.
- **Dependency:** Vite upgraded **7.3.7 → 7.3.8** (`^7.3.8` in `package.json`/lockfile), addressing GitHub Dependabot
  alert #36 (GHSA-p4f5-76q4-ffq7); `npm audit` reported 0 vulnerabilities at upgrade.

### Course/hygiene and documentation

- Added full-route security matrix + rate-limit tests; updated legacy/auth/review/VideoJev tests for the new policy.
- Test-temp trees are disposed at pytest session finish/atexit; recording-script demo password is ephemeral per run (or
  `VLM_DEMO_PASSWORD`); legacy UTF-16/BOM/NUL evidence logs normalised to clean UTF-8; no `.env`, keys, weights, datasets,
  DBs, videos or Office binaries generated/committed by the remediation.
- Truth pass on README, TEST_PLAN (v2.0), INSTALLATION_MANUAL, REQUIREMENTS (v1.4), FINAL_MVP_SCOPE_AND_FUTURE_WORK,
  API_CONTRACTS, IMPLEMENTATION_LOG and this report; missing Week 06–08 reports, Sprint 3/4 reviews/retros, Sprint 5
  backlog/living artifacts, reconciled deliverable registers and slide-by-slide Markdown blueprints (`docs/`, `presentations/source/`).
  **No PPTX/Office files were generated; all course-page uploads remain manual and marked `PENDING HUMAN UPLOAD CONFIRMATION`.**

### Verification snapshot (2026-12-19 final tree; exact timings/evidence in the acceptance report and `docs/evidence/audit-remediation-*`)

- Backend: **511 passed, 9 skipped in 190.71 s**, ruff clean; Alembic single head/current `a3d5c7e9b1f2`, `alembic check`
  clean. The 4 opt-in live-Gemini tests were executed separately with `VLM_RUN_LIVE_GEMINI=1`: **15 passed in 6.76 s**
  (remaining 5 skips are Windows symlink host limits).
- Frontend: **27 files / 323 tests in 2.33 s**, TypeScript + Vite 7.3.8 production build in 1.08 s. Fresh browser QA:
  `integration --beta` RC 0, `--review-integrity` RC 0, `--review-ux` RC 0, `session2-audit` RC 0 (15/15), visual
  preflight **14/14 checks / 25 screenshots / zero errors**. `smoke_e2e.py` **26/26**; WSL2 engine **97 passed in 46.10 s**.
- Isolated default probe: auth required, empty static token, docs 404, API 401s for projects/datasets/admin/media/adapters,
  health 200 dialect-only with no path, `videojev` unavailable/`videojev-4b-unavailable`, `auto_create_schema=false`.
- Live DB `data/vlm_annotate.db` was **not modified** by the remediation and remains at `a3d5c7e9b1f2` (integrity `ok`, FK 0,
  counts preserved). `tmp/` scratch and test temp trees removed; no DSD servers/ports left. Evidence:
  `docs/evidence/audit-remediation-verification-20261219.json` and `audit-remediation-final-zero-regression.txt`.

### GitHub release record (2026-12-19)

- **Verified `main` code tree:** merge commit **`1bdb47d6bf975665ddfb8c0f6d7269207ed24f1e`** (from `fix/audit-remediation` commits `778d5f3`, `e464e00`, `7c0d5e3`, `5b8b961`, `af6e6e4`).
- **GitHub Actions on `1bdb47d`:** Frontend CI [50515724356](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724356) **success**; Backend CI [50515724354](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515724354) **success**; Push on main / CodeQL [50515723930](https://github.com/aslsumen/DSD---VLM-Annotate/actions/runs/50515723930) **success** (actions/python/javascript-typescript).
- **Dependabot alert #36** (GHSA-p4f5-76q4-ffq7, vite): state **fixed**, `fixed_at` 2026-12-19T17:12:47Z, not dismissed.
- A documentation-only release-record commit follows; exact final `main` HEAD is reported in the GitHub release report supplied with the handover.

### Known limitations / not done

No 53-video GPU rerun (2026-12-04 result stays historical), no 20/30-minute GPU runs, no product-footage accuracy
claim, no email transport, no full Verifier workflow, no AWS/
managed deployment/TLS, no multi-browser/physical-device certification, per-process limiter only. See
`docs/ACCEPTANCE_TEST_REPORT_2026-12.md` and `docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md`.

## Unreleased — Beta: member removal, server thumbnails, full candidate paging (2026-12-09)

### Added

- **Password reset and session refresh API** (USR-6, NFR-12/13): `POST /api/v1/auth/refresh` rotates the
  session token (24 h grace after expiry for Beta; the 2 h inactivity rule goes to the customer on Dec 18),
  and `POST /api/v1/auth/password-reset/request` + `/confirm` reset a password with a single-use token that
  burns all other open reset links and signs out every session. No mail transport yet: an administrator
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
