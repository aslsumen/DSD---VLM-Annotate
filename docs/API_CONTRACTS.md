# API Contracts — v1.2 target

**Date:** 2026-11-12 (target) · **Base URL:** `/api` (target) · **Auth:** opaque bearer session tokens (implemented; no JWT; refresh rotation implemented 2026-12-11)
**Implemented API today:** `/api/v1`. Since 2026-11-19/26 it carries the session-auth, dataset and search domain **in
addition to** the legacy project/action one, so §9 is a superset rather than "a different domain".

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

> **2026-12-19 audit-remediation API/security delta (authoritative; supersedes older wording below where it conflicts).**
> - **Fail-closed profile:** `Settings.auth_required` defaults **true**; `.env.example` sets `VLM_AUTH_REQUIRED=true` and `VLM_AUTO_CREATE_SCHEMA=false`; `vlm.ps1`/`vlm.sh` enforce auth-required by default and print the active mode. `-OpenLocal` / `--open-local` (or explicit `VLM_AUTH_REQUIRED=false`) is the only synthetic-admin open-development opt-out and must never be exposed. Open mode (and unit fixtures) retain legacy compatibility.
> - **Legacy project surface under auth-required:** every `/api/v1/projects*` route, `/actions/*`, project uploads/videos/jobs/candidates and project exports require a signed-in **manager** (Administrator or Dataset Administrator): anonymous → `401 UNAUTHENTICATED`, signed-in Annotator → `403 FORBIDDEN`. Project-owned `/videos/{id}`, `/videos/{id}/stream`, `/jobs/{id}*`, `/candidates/{id}*`, `/exports/{id}*` enforce the same manager rule when `dataset_id is None`; dataset-owned rows keep the membership matrix (anonymous 401, annotator 403 where write-restricted, non-member 404, member/admin as designed). A static `Authorization: Bearer <VLM_API_TOKEN>` (when configured) acts as an API-only administrator, not a user session (`/auth/me` still 401).
> - **Metadata and docs:** `GET /api/v1/health` remains public and returns only `database: "sqlite"` (dialect, never a path/URL). `GET /api/v1/adapters` and `GET /api/v1/system/media` require auth (401 anonymous); media diagnostics return availability/version/capabilities, never a local binary path. `/api/docs`, `/api/redoc`, `/api/openapi.json` return 404 under auth-required unless `VLM_EXPOSE_API_DOCS=true`; open local mode keeps them available. `/api/v1/adapters` marks `videojev` unavailable (`version: videojev-4b-unavailable`) unless `video_grounding` and `torch` are importable and the config exists.
> - **Rate limiting / headers:** sliding-window in-process limiter (enabled by default; `VLM_RATE_LIMIT_ENABLED`, `VLM_RATE_LIMIT_WINDOW_SECONDS=60`, `VLM_RATE_LIMIT_MAX_REQUESTS=10`) applies to `POST /api/v1/auth/login`, `/auth/password-reset/request`, `/auth/password-reset/confirm`, `/prompts/refine` → `429 {"code":"RATE_LIMITED",...}` + `Retry-After`. Responses carry `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.
> - **Password reset request:** `POST /api/v1/auth/password-reset/request` returns **501 `EMAIL_DELIVERY_UNAVAILABLE`** while email is disabled (`VLM_EMAIL_BACKEND=disabled`, the default; no orphan token created). Admin-generated single-use links via `POST /api/auth/password-reset/links` / `/auth/users/{id}/password-reset-link` and the `#/reset-password/<token>` UI remain available in every configuration. Only explicit local `VLM_AUTH_DEV_LOG_RESET_TOKENS=true` restores the 202/logged-dev-token behaviour without email.
> - **Email delivery (2026-12-22):** with `VLM_EMAIL_BACKEND` set (`smtp`, `console` or a custom class; INSTALLATION_MANUAL §5.3), the reset request answers `202` with the same body for every well-formed address, **before** any database work: the account lookup, the token and its email run after the response, so neither content nor timing reveals whether the account exists (#99). Only an active account gets a token and an email. `POST /api/v1/auth/invitations` queues an invitation email in the invitation's transaction and returns `email_delivery: "queued"` (`"not_configured"` without email); the token is still returned once, as a fallback. The worker checks link validity just before sending, retries failures with backoff, gives up a send whose outcome is unknown instead of repeating it, and clears message bodies after delivery or final failure. Revoking a link removes outstanding messages from `email_outbox`. SMTP delivery already in progress cannot be recalled. `GET /api/v1/health` reports `email_delivery: true|false` so the sign-in pages can offer the reset form.
>   With delivery enabled, invitations, reset requests and test sends require a single bare recipient address. Lists, comments and display names return `422 INVALID_EMAIL` before account lookup. Sign-in and manual link generation still accept legacy identifiers.
>   **Email page (Administrator only; 401 anonymous, 403 other roles):** `GET /api/v1/admin/email` returns the delivery settings the API runs with (`backend`, `smtp` host/port/security/username/timeout, `mail_from`, `public_url`, `max_attempts`, `templates_overridden`; never the SMTP password), `queue` counts, `oldest_due_at`, `stuck_since` (oldest sending attempt whose worker has not renewed it for 10 minutes, otherwise null), `delivery_late` (an email is overdue by at least 5 minutes or an attempt is stuck) and up to 20 `issues` from the same SQL snapshot (emails that failed at least once: kind, recipient, status, attempts, last error, next attempt; never a body or link). `POST /api/v1/admin/email/test` `{to}` sends one email at once, bypassing the queue: `200 {to, sender}`, `409 EMAIL_DISABLED`, `422 INVALID_EMAIL`, `502 EMAIL_TEST_FAILED` with a predefined diagnostic and optional SMTP code; it is rate-limited like sign-in. `DELETE /api/v1/admin/email/failed` removes all given-up emails, including those beyond the latest 20 issues, and returns `{removed}`. The settings cannot be changed through the API.
> - **Tests/evidence:** `backend/tests/test_security_matrix.py`, `test_rate_limit.py`, updated `test_dataset_authz.py`, `test_auth_refresh_reset.py`, `test_videojev.py`; full gates in `ACCEPTANCE_TEST_REPORT_2026-12.md` §1.2/§10.4.

## 1. Conventions

- JSON bodies; UTF-8; ISO-8601 UTC timestamps.
- **Time unit:** seconds, relative to the source video, half-open `[start, end)`; UI displays `mm:ss`.
- **Long operations return `202`** plus an id; clients poll the status endpoint.
- **Pagination envelope** for lists:
  ```json
  {"items": [...], "total_items": 100, "current_page": 1, "page_size": 20}
  ```
- **Error envelope:** `{"code": "SNAKE_CASE", "message": "human readable", "details": {...}}`
  with stable codes (`UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND`, `VALIDATION_ERROR`, `CONFLICT`,
  `RATE_LIMITED`, `INTERNAL_ERROR`).
- **Authorization:** every route checks the global role and dataset scope. Annotators can only read assigned
  datasets and review their candidates; Dataset Administrators additionally manage their own datasets, upload,
  define prompts, launch searches, invite users within their scope and export; Administrators can do everything.
- **Media:** never public. Implemented for session auth: `POST /auth/media-session` (Bearer) sets the HttpOnly `vlm_media` cookie, accepted only by `GET /videos/{id}/stream` and `GET /candidates/{id}/clip` (Range supported); logout clears it. Export archives and thumbnails are fetched with the Bearer header. Short-lived signed URLs remain a design option for CDN/object-storage delivery.

## 2. Authentication and accounts

| Method | Endpoint | Body | Success | Notes |
|---|---|---|---|---|
| POST | `/api/auth/login` | `{email, password}` | 200 + session/token | Neutral error for unknown email or wrong password; 5 failures/15 min → 15 min block (NFR-14) |
| POST | `/api/auth/logout` | — | 204 | Revokes the server-side session (NFR-12) |
| POST | `/api/auth/refresh` | — (bearer session token) | 200 | Rotates the session; 24 h grace after expiry for Beta. Refuses an idle session with 401 `SESSION_INACTIVITY_EXPIRED`. Errors: 401 `INVALID_SESSION`, `SESSION_EXPIRED` |
| POST | `/api/auth/password-reset/request` | `{email}` | 202 `{detail}` when email delivery is configured (or `VLM_AUTH_DEV_LOG_RESET_TOKENS=true`); **501 `EMAIL_DELIVERY_UNAVAILABLE`** otherwise | Same answer and timing for known and unknown addresses; the link is emailed to active accounts only. Without email, refuses to mint an undeliverable token and directs the user to an Administrator-generated link |
| POST | `/api/auth/password-reset/links` | `{user_id}` or `{email}` (Administrator) | 201 `PasswordResetLinkOut` | Admin-generated single-use link like an invitation; token shown once, 30-minute expiry; burns older open links for that account. Also `POST /api/auth/users/{id}/password-reset-link` |
| POST | `/api/auth/password-reset/confirm` | `{token, new_password}` | 200 `{detail}` | Single-use token; burns all open links of the user and revokes all sessions. Errors: 400 `INVALID_RESET_TOKEN`, 422 `PASSWORD_TOO_SHORT` / `PASSWORD_TOO_LONG` |
| GET | `/api/me` | — | 200 `{id, email, full_name, role, organization, datasets[]}` | Used by route guards |
| POST | `/api/users/invitations` | `{email, full_name, role, organization?, dataset_ids?}` | 201 `{id, expires_at}` | Admin, or Dataset Admin for datasets they manage (CE-2) |
| POST | `/api/users/invitations/accept` | `{token, password, full_name?}` | 201 + session | Single-use, 48 h (NFR-11) |
| GET | `/api/users` | `?role=&page=` | 200 paginated | Admin sees all; Dataset Admin sees annotators |
| PATCH | `/api/users/{id}` | `{role?, status?, dataset_ids?}` | 200 | Role change, deactivation (USR-7), dataset assignment |

## 3. Datasets and videos

> **Note (2026-11-26).** This table is the *target* contract from the design documents. Design Description v1.2
> §4.3 drops `use_case`, so `POST /api/datasets` should take `{name}` (a free-text name) and `PATCH` should not
> accept it. For what is implemented **today** see §9 — including `POST/GET /api/v1/datasets/{id}/videos` and the
> fact that a dataset video lives under `videos.dataset_id` while the legacy project routes stay open.

| Method | Endpoint | Body | Success |
|---|---|---|---|
| POST | `/api/datasets` | `{name}` | 201 `Dataset` |
| GET | `/api/datasets` | `?page=` | 200 paginated (assigned only) |
| GET | `/api/datasets/{id}` | — | 200 `{dataset, videos[], searches[]}` |
| PATCH | `/api/datasets/{id}` | `{name?, assigned_user_ids?}` | 200 (today membership is `POST /datasets/{id}/members`; there is no `PATCH` and no way to revoke a membership yet) |
| DELETE | `/api/datasets/{id}` | `If-Match: <deletion_etag>` | 204 (cascade videos/searches/candidates/memberships) — implemented as `DELETE /api/v1/datasets/{id}` (2026-12-21), also removing review decisions and exports; `409 DATASET_BUSY` while work is queued or running |
| POST | `/api/datasets/{id}/videos` | multipart `file` (MP4, 720p/1080p, ≤5 min MVP / ≤30 min Should) | 201 `Video(status=ready)` after probe |
| GET | `/api/datasets/{id}/videos` | `?page=` | 200 paginated |
| GET | `/api/videos/{id}/playback-url` | — | Not implemented (design option: signed, short-lived URL) |
| GET | `/api/v1/videos/{id}/stream` | `Range` | 200/206; Bearer header or the `vlm_media` cookie |

## 4. Searches and candidates

| Method | Endpoint | Body | Success |
|---|---|---|---|
| POST | `/api/datasets/{id}/searches` | `{prompt, model_config_id?}` | **202** `{search_id}` |
| GET | `/api/searches/{id}` | — | 200 `{id, status, progress, video_results[], error}` |
| GET | `/api/datasets/{id}/searches` | `?page=` | 200 paginated (history/reuse) |
| GET | `/api/searches/{id}/candidates` | `?video_id=&review_status=&min_confidence=&page=` | 200 paginated, all videos in one list |
| GET | `/api/candidates/{id}` | — | 200 `Candidate` |
| PATCH | `/api/candidates/{id}` | `{start_s?, end_s?, review_status, note?}` | 200 `Candidate` |

**Search status:** `queued | running | done | failed`.
**Candidate:** `{id, search_id, video_id, original_start_s, original_end_s, start_s, end_s, confidence,
preview_url, review_status, reviewer_email, reviewed_at, needs_review, review_reasons[]}`.
**Review status:** `pending | accepted | rejected`. Unreviewed (`pending`) is never exported as a negative.

Validation: `0 ≤ start_s < end_s ≤ video.duration_s`; adjusted boundaries stored in `start_s`/`end_s`,
raw model output remains in `original_*`.

## 5. Export

| Method | Endpoint | Body | Success |
|---|---|---|---|
| POST | `/api/exports` | `{dataset_id, search_id?, include_rejected?}` | **202** `{export_id}` |
| GET | `/api/exports/{id}` | — | 200 `{status, item_count, size_bytes, download_url?}` |
| GET | `/api/exports` | `?dataset_id=&page=` | 200 paginated history |
| DELETE | `/api/exports/{id}` | — | 204 (not while running) |

Status: `queued | running | done | failed`. The artifact is the OpenLABEL-based JSON proposed in
`DESIGN_DESCRIPTION.md` §9 (pending customer confirmation), optionally with clips.

## 6. Engine service (internal, GPU host) — not built

> **Status 2026-11-16:** this HTTP service is not built and is no longer planned. The engine (`video_grounding/`) is a
> library the worker calls in-process through the `videojev` adapter ([ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md));
> its HTTP server was removed. The table is the earlier target design only.

Not called by the browser. Worker → engine:

| Method | Endpoint | Body/Result |
|---|---|---|
| POST | `/v1/jobs` | `{video, prompts:[{query_id,text}]}` → 202 `{job_id}` |
| GET | `/v1/jobs/{id}` | `{state, progress, error, n_events}` |
| GET | `/v1/jobs/{id}/events` | event list with times, flags, scores |
| GET | `/v1/jobs/{id}/clips/{event_id}` | MP4 preview |
| POST | `/v1/jobs/{id}/reviews` | review decisions for KPI computation |
| POST | `/v1/jobs/{id}/retry` | resume a failed job |
| GET | `/v1/health` | `{model_id, model_loaded, queue_length}` |

## 7. Health and operations

`GET /api/health` → `{status, version, database, engine, queue}` (liveness/readiness for NFR-10).

## 8. Compatibility and versioning

- Target paths are `/api/...`; the implemented API is `/api/v1/...`. During migration, `/api/v1` was intended to be
  frozen with the new contract behind `/api/v2` (or under `/api` with a version header).
  **Resolved 2026-11-20:** the team extends `/api/v1` additively instead — the new dataset/auth/search routes are
  new paths, so no frozen endpoint changes. Existing `/api/v1` responses keep their shape; deprecated legacy
  routes will be removed at cutover, not versioned away.
- Additive fields are allowed; enum changes require a version bump; OpenAPI is generated from Pydantic models.

## 9. Implemented API today (frozen reference)

| Area | Endpoints |
|---|---|
| Projects/actions | `POST/GET /api/v1/projects`, `GET/PATCH/DELETE /api/v1/projects/{id}` (delete also removes its videos' `engine/features/video-<id>` and its jobs' `engine/job-<id>` directories), `POST/GET /api/v1/projects/{id}/actions`, `PATCH/DELETE /api/v1/actions/{id}` (delete removes the action with its candidate jobs, candidates, annotations, clips and engine work directories, but not the video's feature cache; a worker still running one of those jobs drops its result at the next lease fence) |
| Videos | `POST/GET /api/v1/projects/{id}/videos`, `GET/DELETE /api/v1/videos/{id}` (delete also removes `engine/features/video-<id>` and the `engine/job-<id>` directories of its jobs), `GET /api/v1/videos/{id}/stream` |
| Jobs | `POST /api/v1/videos/{id}/jobs`, `POST /api/v1/projects/{id}/actions/{action_id}/jobs` (batch), `GET /api/v1/jobs` (filters `project_id`, `video_id`, `action_id`, `status`, `limit`), `GET /api/v1/jobs/{id}`, retry (failed or canceled jobs; queued/running jobs answer `409 JOB_NOT_RETRYABLE`), cancel (queued or running jobs; `409 JOB_NOT_CANCELABLE` otherwise), `GET /api/v1/jobs/{id}/candidates` |
| Review | `GET /api/v1/projects/{id}/candidates`, `GET /api/v1/candidates/{id}`, `PUT/DELETE /api/v1/candidates/{id}/annotation`, `GET /api/v1/candidates/{id}/clip`, `GET /api/v1/candidates/{id}/thumbnail`; candidate responses project only the caller's own independent annotation (`review_state`, `review_version`, ETag) |
| Export | `POST/GET /api/v1/projects/{id}/exports`, `POST/GET /api/v1/datasets/{id}/exports`, `GET/DELETE /api/v1/exports/{id}`, `GET /api/v1/exports/{id}/download` |
| Auth (Sprint 3) | `POST /api/v1/auth/bootstrap` (`X-Bootstrap-Token`, first admin only), `POST /api/v1/auth/login`, `POST /api/v1/auth/accept-invitation`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/invitations`, `GET /api/v1/auth/users` (Administrator: every account; Dataset Administrator: Dataset Administrators and Annotators only; Annotator `403`), `PATCH /api/v1/auth/users/{id}` (Administrator; `{role?, is_active?}` → `UserOut`; `409 CANNOT_CHANGE_OWN_ACCOUNT`, `409 LAST_ADMINISTRATOR`; deactivation revokes every session and open reset link; reactivation clears `failed_login_count` and `locked_until`, USR-7), `POST /api/v1/auth/password-reset/request`, `POST /api/v1/auth/password-reset/confirm`, `POST /api/v1/auth/password-reset/links` (Administrator), `POST /api/v1/auth/users/{id}/password-reset-link` (Administrator) |
| Datasets (Sprint 3) | `POST/GET /api/v1/datasets`, `GET /api/v1/datasets/{id}`, `GET /api/v1/datasets/stats`, `DELETE /api/v1/datasets/{id}` (requires `If-Match`, 204, Administrator or Dataset Administrator with access; removes videos, searches, candidates, review decisions, exports and memberships, and queues their files for removal; `409 DATASET_BUSY` with `{searches, jobs, exports}` counts while a search, video job or export is queued or running), `GET/POST /api/v1/datasets/{id}/members`, `DELETE /api/v1/datasets/{id}/members/{user_id}`, `POST/GET /api/v1/datasets/{id}/videos`, `POST/GET /api/v1/datasets/{id}/exports` |
| Prompt refinement (optional) | `POST /api/v1/prompts/refine` with `{prompt, instructions?}` → `{refined_prompt, improvements[], suggestions[], model}`; `instructions` is optional extra guidance — when absent/blank the backend applies its built-in VLM rewrite instruction. Uses `GEMINI_API_KEY`; primary `VLM_GEMINI_MODEL` (`gemini-3.5-flash-lite`), with `VLM_GEMINI_FALLBACK_MODELS` tried only on transient provider/model-load errors. Returns `503 GEMINI_NOT_CONFIGURED` when absent; `504 GEMINI_TIMEOUT` and `502 GEMINI_REQUEST_FAILED` carry structured codes |
| Searches (Sprint 3) | `POST /api/v1/datasets/{id}/searches` (202, fan-out, optional `Idempotency-Key`), `GET /api/v1/datasets/{id}/searches` (list, filters `status`, `limit`, `offset`), `GET /api/v1/searches/{id}` (aggregated status + per-video results), `POST /api/v1/datasets/{id}/searches/{search_id}/cancel` (200, idempotent once settled), `POST /api/v1/datasets/{id}/searches/{search_id}/retry` (202, re-queues only failed or canceled videos; `409 SEARCH_NOT_RETRYABLE` when none), `POST /api/v1/datasets/{id}/searches/{search_id}/extend` (202, DS-7: queues the dataset's ready videos the search has not covered; `409 SEARCH_UP_TO_DATE` when none; `SearchDetailOut.new_videos` counts them), `GET /api/v1/searches/{id}/candidates` (filters `review_state`, `verdict`; `limit` 1…1000, `offset`) |
| System | `GET /api/v1/health` (public, dialect only; no path; `email_delivery` flag), `/api/v1/adapters` + `/api/v1/system/media` (auth required, paths redacted), `/api/docs` + `/api/openapi.json` (404 under auth-required unless `VLM_EXPOSE_API_DOCS=true`) |

**Session authentication (implemented).** The target contract in §2 uses `/api/auth`; the implementation is
mounted at `/api/v1/auth`. Passwords are PBKDF2-HMAC-SHA256 with a per-user salt; only SHA-256 hashes of session
and invitation tokens are stored. Sessions expire after `VLM_AUTH_SESSION_HOURS`; an authenticated request slides `user_sessions.last_activity_at` (throttled), and a session idle beyond `VLM_SESSION_INACTIVITY_TIMEOUT_SECONDS` (default 7200 s = 2 h) is revoked and answers 401 `SESSION_INACTIVITY_EXPIRED`; invitations are single-use and
expire after `VLM_AUTH_INVITATION_HOURS`.

**Sign-in failures (NFR-14, AT-09).** Each failure counts toward `VLM_AUTH_MAX_FAILED_LOGINS` for a sliding
window of `VLM_AUTH_FAILED_LOGIN_WINDOW_MINUTES`. A failure exactly that old has expired. Reaching the threshold
locks the account for `VLM_AUTH_LOCKOUT_MINUTES`. The defaults are 5 attempts, a 15-minute window and a
15-minute lock. The server evaluates both time limits after acquiring the account lock.

A failure dated after the server's current time (the clock was moved back, or another server's clock is ahead)
does not count yet. The server keeps every such failure, and each one counts once the clock reaches it, until
it expires. An account that would hold more than 10 × `VLM_AUTH_MAX_FAILED_LOGINS` unexpired failures, which
takes repeated backward clock steps, is locked instead of losing one. A failure that has expired when a later
one is recorded is removed for good, even if the clock then moves back. A lock keeps its original end time, so moving the clock back extends the wait by the same amount.
A password reset or a reactivation clears the lock.

`POST /auth/login` returns the same `401 INVALID_CREDENTIALS` body for an unknown email, a wrong password
and a locked account. Each case runs one password check, using a dummy hash for an unknown email to reduce
timing differences. During a lock, even a correct password receives this response. Attempts during the lock
neither count nor extend it. Outside a lock, a wrong password counts even on a deactivated account, and a
correct password on that account receives `403 ACCOUNT_DISABLED`. The API no longer returns `ACCOUNT_LOCKED`.

Sign-in allows up to 5 seconds per database lock acquisition. A lock timeout rolls back the transaction,
leaving failure history unchanged and creating no session. On SQLite, contention for the single writer
returns `503 SIGN_IN_BUSY` for every email. On PostgreSQL, timeouts during account lookup, row locking,
failure recording or session creation all return the same `401 INVALID_CREDENTIALS` as an unknown email.
The server logs a warning in both cases.

A role is read from the database on every request, so a role change applies server-side at once; the SPA re-reads `GET /auth/me` every 30 s (`SESSION_CHECK_INTERVAL`), so an open workspace shows the new role's navigation within about 30 s. Enforcement is behind `VLM_AUTH_REQUIRED` (default **`true`** since 2026-12-19; open local mode is explicit opt-out, so a fresh dev demo
remains open): when enabled, the **auth, dataset and search** routes reject anonymous calls with
`401 UNAUTHENTICATED`.
The legacy project/action routes are manager-gated under auth-required since 2026-12-19 (anonymous 401, annotator 403); the static `VLM_API_TOKEN` remains an API-only administrator escape hatch, but since 2026-11-25
they also resolve a session principal and enforce the dataset boundary (see "Dataset authorization on the shared
routes" below); media playback uses the session cookie described under "Media" above; the legacy `VLM_API_TOKEN` mode still cannot play media (R-18). Session refresh (rotation, 24 h Beta grace) and password reset
(single-use tokens, emailed when `VLM_EMAIL_BACKEND` is set; see "Email delivery (2026-12-22)") are implemented under `/api/v1` since 2026-12-11. Paging is `limit`/`offset` on the search list and
both candidate listings; no other collection is paged. Dataset
assignment uses `dataset_memberships`. Adding a deactivated account by email or user ID returns
`409 ACCOUNT_DISABLED`. Existing memberships survive deactivation. Dataset videos are uploaded through `POST /api/v1/datasets/{id}/videos`;
the legacy `/projects/{id}/videos` route remains for existing projects. **Decided (2026-11-20):** the new dataset,
auth and search routes are added **additively under `/api/v1`** rather than behind `/api/v2`, because they are new
paths that change no frozen endpoint — §8's "decide in Sprint 3" is resolved in favour of extending `/api/v1`.

Behavioural guarantees of that API (timestamps, unreviewed semantics, error envelope, range streaming) are
tested by the pytest suite (see [TEST_PLAN.md](TEST_PLAN.md) for the current inventory; the four live-Gemini
tests skip when the provider is unavailable). They are the part to carry into the new contract.

**Dataset list and deletion.** Dataset responses include an opaque `deletion_etag` that identifies the dataset
by its ID and UTC creation time. The list can be filtered immediately. `GET /api/v1/datasets/stats` returns
one row per accessible dataset with `deletion_etag`, `videos`, `searches`, `total` candidates and `reviewed`
candidates for the current reviewer. Match rows by tag so a reused ID never inherits an older card.

For `DELETE /api/v1/datasets/{id}`, send the exact `deletion_etag` from the confirmed dataset in the
`If-Match` header, including the double quotes. Missing headers return `428 DATASET_PRECONDITION_REQUIRED`.
A stale tag or wildcard returns `412 DATASET_CHANGED`. Refresh and ask for confirmation again before retrying.
The tag identifies a particular creation of the dataset and remains stable as its contents change.
The browser also sends the displayed counts as optional query parameters `expected_videos` and
`expected_searches`. A mismatch under the deletion lock returns `412 DATASET_CHANGED` and requires
a new confirmation. These counts do not detect replacements or changes to individual annotations.

The server checks access, identity and active work under a dataset lock. A `204` means the database deletion
and the file cleanup queue have committed together. The request attempts a bounded first batch. The worker
removes remaining files in batches. Each sweep reserves at least one slot for the oldest entries and prioritizes
the fewest failures for the rest. A failed key returns to the tail with its original creation time and error history.

**IDs are never reused (2026-12-22).** Every SQLite table is `AUTOINCREMENT` (migration `b7f3e1a9c5d2` rebuilds
existing databases; PostgreSQL sequences never reuse a value). A request that still names a row of a deleted dataset
(a candidate decision with `If-Match`, a video, a membership, a search) therefore answers `404` instead of acting
on a newer row, and an `engine/job-<id>` or `engine/features/video-<id>` cleanup never meets a new owner. Review
writes (`PUT`/`DELETE /candidates/{id}/annotation`) take the dataset lock like the other dataset writers, so a
deletion either completes before them (`404 CANDIDATE_NOT_FOUND`) or waits for their commit; cancelling a search
whose dataset is deleted after the last cancellation answers `404 SEARCH_NOT_FOUND`.

**Client use (2026-12-07, updated 2026-12-09).** The dataset page uses `GET/POST /api/v1/datasets/{id}/members`
(`{email}`) and `DELETE /api/v1/datasets/{id}/members/{user_id}` (204; `404 MEMBER_NOT_FOUND`; a Dataset
Administrator may only remove annotators, never themselves). A Dataset Administrator may add, and invite through
`POST /api/v1/auth/invitations`, Annotators and Dataset Administrators; adding or inviting an Administrator is
`403 FORBIDDEN` (2026-12-21, USR-4/CE-2). The review screen reads
`GET /api/v1/searches/{id}/candidates?limit=1000&offset=…` until a page is incomplete, and
`GET /api/v1/candidates/{id}/thumbnail` (`image/jpeg`) for list pictures.

**Job cancel and lost workers.** `POST /api/v1/jobs/{id}/cancel` works on `queued` and `running` jobs; a running
worker stops at its next progress tick and its result is discarded. A running job whose worker stops
heart-beating is requeued with `error_code=WORKER_LOST` (status `queued`, attempts kept), or set to `failed`
with `error_code=WORKER_LOST` once `max_attempts` is exhausted. Cancellation wins over everything the worker does
afterwards: every write the worker makes (progress, result, failure) is fenced on
`(id, status='running', attempts)`, including the pre-execution adapter lookup — a job canceled between the claim
and that lookup stays `canceled`, and its `SearchVideo` keeps `failed` / "Job canceled" rather than the adapter
error.

**Batch jobs.** `POST /api/v1/projects/{project_id}/actions/{action_id}/jobs` with body
`{"video_ids": [1, 2] | null, "adapter": "videojev" | null, "params": {}}` queues one job per video and returns
`202` with a list of `JobOut`. `video_ids` omitted/null means every `ready` video in the project; duplicates are
ignored. Errors: `404` unknown project/action/video, `409 PROJECT_MISMATCH` (action or video in another
project), `409 VIDEO_NOT_READY` (a listed video is not ready). An optional `Idempotency-Key` header is applied
per video as `<key>:<video_id>`, so repeating the request returns the same jobs. Keys longer than 100
characters are rejected with `422` on both job endpoints (the column is 128 wide).

**Search idempotency.** `POST /api/v1/datasets/{dataset_id}/searches` accepts an optional `Idempotency-Key`
header (≤100 characters). Unlike the batch job route, the key is stored **on the `searches` row itself**
(`searches.idempotency_key`, globally unique) rather than suffixed per video: the search is the unit of
de-duplication, so a repeated request returns `202` with the existing search and its current per-video state
instead of fanning out a second time.

The request itself is recorded too, in `searches.request_scope_json`: a canonical JSON snapshot of `dataset_id`,
`prompt`, `params`, `adapter_name` and the requested `video_ids` (`null` when the caller omitted them). A replay
is compared against that snapshot, never against the live rows, so deleting a video the search was created for
does not make the original request stop matching itself. Equal requests store equal text (`sort_keys`, compact
separators) and the comparison is a set comparison for `video_ids`, so video order and duplicate ids are not a
different request.

| Field | Part of the match | Note |
|---|---|---|
| `dataset_id` | yes | a key is scoped to one dataset |
| `prompt` | yes | whitespace-stripped by the schema first |
| `params` | yes | exact canonical equality of the dict, no tolerance |
| `video_ids` | yes | treated as a set; `null` (= every ready video) is distinct from any explicit subset |
| `adapter_name` | yes | stored resolved, so omitting it equals naming the configured default |
| `title` | no | presentation only |
| resolved video set | no | derived at creation, and later uploads/deletions must not change the request identity |

Reusing a key for a different request is rejected with `409 IDEMPOTENCY_KEY_REUSED` and
`details.mismatched_fields` naming every field that differs. When `video_ids` was omitted the original request
meant "every ready video", so a video uploaded later does not turn a legitimate replay into a conflict. Rows
written before the column existed store `{}`. For these rows the API logs a warning and compares the dataset and
prompt. For explicit selections it also compares the surviving search videos uploaded by the creation time of
the search. This excludes later extensions. Deleted original selections cannot be reconstructed.

**Search extension (DS-7).** `POST /api/v1/datasets/{id}/searches/{search_id}/extend` (Administrator or Dataset
Administrator with access) adds one `SearchVideo` and one queued job per ready video of the dataset that the search
has no row for, with the adapter and `params` stored in the search's request scope; finished, running and failed videos
are left alone, and the search re-derives `queued`/`running` until the new videos finish. A search created with explicit
`video_ids` only takes videos uploaded after it, so the videos left out of the selection stay out. It returns `202` with
the search, or `409 SEARCH_UP_TO_DATE` when nothing is new (also the answer to a concurrent second call). `GET
/searches/{id}` and the other `SearchDetailOut` responses carry `new_videos`, the number of videos this call would queue.
The API reads the search status, video rows, counts and eligibility in a single query so an extension cannot split
a detail response across two states. Extensions take the dataset lock before locking the search. Removing a video
takes the exclusive dataset lock before collecting affected searches, preventing new links during removal.
An extension commits the queued jobs and reopened search status together. The worker and extension serialize
status updates using a PostgreSQL row lock or a SQLite writer reservation. A worker finishing the last old video
therefore cannot overwrite the extension with a stale `done` status. Extension leaves the stored creation scope
unchanged so that a replay with the original `Idempotency-Key` still matches.

Older searches without a recorded scope only accept uploads made after search creation. This protects videos that
may have been deliberately excluded. The API recovers the adapter and parameters from the remaining jobs when
they agree. If the configuration is missing, invalid or ambiguous, the API returns
`409 SEARCH_CONFIGURATION_UNAVAILABLE` without queuing any jobs. Start a new search to choose a configuration.
The `new_videos` count measures video eligibility independently of model availability.

**Search cancel and restart.** `POST /api/v1/datasets/{id}/searches/{search_id}/cancel` cancels every `queued` or
`running` video of the search and returns `200` with the settled search; it is idempotent, so a retry after a flaky
connection returns the already-settled search unchanged instead of failing. `POST .../searches/{search_id}/retry`
re-queues **only** the videos whose job failed **or was canceled**, leaving finished videos alone, and returns
`202`; it answers `409 SEARCH_NOT_RETRYABLE` when no video is eligible. An all-canceled search (status
`failed` from "Job canceled") is therefore restartable through the same endpoint. Both actions require an
Administrator or a Dataset Administrator with access. Search retries and direct job retries publish the queued
video and the reopened parent together, clearing `finished_at` and the previous search error in that commit.
If a video disappears before the search retry locks the dataset, it returns `404 VIDEO_NOT_FOUND` and rolls
back the replacement jobs. Reload the search before retrying.

Restart is idempotent under concurrency. Two retries released together both queue a replacement job, but each one
installs it on the `SearchVideo` with a conditional update on the current link
(`id = :row AND job_id = :old_job AND status = 'failed'`). Exactly one update matches; the loser deletes the job it
just queued and still answers `202` with the current search, so a double click leaves one replacement per video
instead of two. The superseded job keeps its terminal `failed` or `canceled` status for history and can no longer be started:
`POST /api/v1/jobs/{job_id}/retry` answers `409 JOB_SUPERSEDED` for a search job whose `SearchVideo` no longer points
at it, and the worker refuses to run one. Enqueueing a replacement under a deterministic `Idempotency-Key` was
considered and rejected: two concurrent inserts of the same key would collide on the unique constraint and poison
the transaction, while the conditional update already guarantees a single survivor.

**Candidates of a replaced or repeated attempt (#151).** A video's candidates in a search belong to the job its
`SearchVideo` points at, so lists, counts and exports show each prediction once. An attempt can stop after it has
written candidates, for example when it is cancelled while its preview clips are being cut:
- `POST .../searches/{search_id}/retry` deletes the unreviewed candidates of the replaced job, with their clips, in
  the transaction that installs the new job. A candidate reviewed by anyone moves to the new job and keeps its `id`,
  decisions, corrections and ETags. `GET /api/v1/jobs/{job_id}/candidates` then returns `[]` for the replaced job.
- When the new attempt writes its predictions, one with the same start and end (to the millisecond) as a reviewed
  candidate reuses that candidate. A reviewed candidate that is not predicted again stays, ranked after the new ones.
  A job that runs again under the same id (job retry, lost worker) follows the same rule.
- Saving a decision on a candidate that a new attempt has replaced answers `404 CANDIDATE_NOT_FOUND`. Reload the list.

The API's `job_id` identifies the current owner. In the export manifest, `job` and `provenance` identify the
attempt that produced the prediction. An exact match updates the score, model notes and provenance together.
An unmatched reviewed candidate retains its original prediction, even when the same job restarts with a new
adapter version.

`reconcile_search_state` applies these rules to historical duplicates. If both copies were reviewed, both stay.
Before discarding a duplicate, the worker checks for a nonempty preview file. If the reviewed candidate's
file is missing, the worker reuses the other copy's file when available. A transient storage error defers
the repair. A live retry regenerates missing or empty previews, including those marked `ready`.

Cancellation and terminal failure mark outstanding previews `failed` for that job. A worker that loses its
lease while another attempt is still scheduled leaves those previews `pending`. Reviewers can use the
source video when no preview is available.

**Search status aggregation.** A `Search` mirrors its `SearchVideo` rows: `queued` (all queued), `running` (any
running, or a mix of queued with done/failed), `done` (all done — or no rows left, i.e. every video was deleted),
`failed` (all failed), `partial` (no queued/running left, at least one done and one failed). `finished_at` is
stamped once on entering a terminal state and is not bumped by later re-derivations; `error_message` carries the
first failed video's reason when the search is `failed`. Workers recompute the aggregate after committing their
video changes so a worker finishing the last video can see a peer's completion. Each recalculation releases
its own lock even if the search no longer exists. When the caller supplies the transaction, it retains the lock
until commit or rollback.

**Job / SearchVideo / Search write atomicity.** Job state changes and their `SearchVideo` updates commit together.
Extensions, retries and video deletions also derive the parent inside that transaction, then reconcile it after
commit. Worker completions and cancellations derive the parent after the job and video commit.
The first child write, which paints the `SearchVideo` `running` in
`execute_job`, is fenced against the job's ownership first: a cancel or reclaim landing between the claim and the
start of execution aborts with `JobInterrupted` and leaves the canceled row alone instead of resurrecting it.
The worker additionally runs `reconcile_search_state` on every tick: it repaints any `SearchVideo` row that disagrees
with its job (job is the source of truth), and re-derives any `Search` still `queued`/`running`/`partial` whose videos
have all settled — plus any terminal `done`, `failed`, or `partial` Search that still has a `queued`/`running` video.
It is idempotent and a no-op on a consistent
database, so it repairs rows written by older builds or torn by a hard kill without masking a live write path. Its
return value counts both kinds of repair — repainted `SearchVideo` rows and `Search` aggregates that actually moved — so
`0` means the database was consistent.

Because the sweep reads a page and writes it later, the repaint is a conditional update that re-asserts **both** the job
status and the `SearchVideo` status it observed: if a worker finished or requeued one of those videos while the sweep was
paused, the write matches nothing, the sweep drops its stale view and the next tick observes the newer state. A
finished video is therefore never dragged back from `done` to `running`, and the aggregate derived from it is never
rewritten from the stale page. One residual window is accepted: an ABA on the job (`queued → running → queued` by the
reaper between read and write) can let an old observation through; it is self-healing on the next tick and can never
lose a newer *finished* result.

**Video deletion is a single transaction.** `DELETE /api/v1/videos/{id}` detaches the video from its searches, drops the
`Video` row (which cascades to its `processing_jobs` and `candidates`) and commits, and only then re-derives each affected
`Search`. The settle cannot join the same transaction because it has to see a peer worker's committed row; deriving it
inside would let a crash leave the video alive while its search already reported `done` with zero videos. Stored files
are removed only after the commit, so a rolled-back delete never orphans a surviving row. Because the DDL cascades, the
job history of a deleted video disappears with it — that is intended, and it is why an in-flight job on the video is
abandoned rather than stranded: a statement failure afterwards (`SQLAlchemyError`) rolls the session back, re-reads the
job and, if the row is gone or was taken over, simply returns instead of raising `PendingRollbackError`.

**Storage cleanup survives the commit.** Unlinking the bytes after the delete commits leaves a window where a crash
would strand them with no row left to name them, so the delete does not unlink directly: in the *same* transaction as
the row delete it inserts `pending_deletions` intent rows (`storage_key`, `is_tree`, `reason`), and only drains them
afterwards. The `pending_deletions` queue is therefore the record of what still has to go, and a process that dies
between the commit and the unlink leaves the work queued rather than lost. The worker drains it on every tick
(`purge_storage`, before claiming a job, inside a `try/except` so a locked file can never stop job processing) and each
delete attempts an immediate cleanup batch. The sweep checks for abandoned preview clips, engine directories
and export archives after `VLM_STORAGE_GC_GRACE_SECONDS` (default 300 s). It preserves referenced files,
active writers, retryable engine work and live video feature caches. New export names include the export ID and
a unique attempt identifier. A canceled worker discards its unpublished ZIP, and the sweep recovers abandoned
ZIP and partial files after a crash. A key that `path_for` rejects is dropped from the queue instead of retried forever.
A queued deletion checks the current owner before unlinking, including after SQLite reuses an ID.
A temporary directory-removal error retains the intent. Each preview extraction writes to a unique
key. A pending candidate with a running job protects its output through publication, even past the grace period.

**Candidate list filters.** `GET /api/v1/projects/{id}/candidates` and `GET /api/v1/searches/{id}/candidates`
accept `review_state` (`reviewed` / `unreviewed`) and `verdict` (`true_positive` / `false_positive`) together.
`unreviewed` means "no annotation row", so `review_state=unreviewed&verdict=…` is an empty list, never an error.

**Candidate paging.** Both candidate listings take `limit` (1…1000, default 200) and `offset` (default 0), applied
after the filters, and order by `video_id`, `start_seconds`, `rank` and finally `id`. The `id` tiebreaker makes the
order total, so a page boundary inside a tie cannot repeat or skip a row; offsets past the end return `[]`. A caller
that wants the old "give me everything" behaviour asks for `limit=1000` and pages from there.

**Candidate thumbnails.** `GET /api/v1/candidates/{id}/thumbnail` returns one JPEG frame from the middle of the
candidate interval (`image/jpeg`, `Cache-Control: private, max-age=86400`, `ETag`). It is extracted per request from
the source video and never written to storage: a thumbnail file under `clips/` would be collected by the orphan sweep,
which only keeps keys recorded on a `Candidate` row. A missing candidate or video is `404`, and an extraction failure
is `404 THUMBNAIL_NOT_AVAILABLE` with `details.error`, never a 500. Authorization matches the clip route.

**Dataset authorization on the shared routes.** The by-id routes inherited from the single-project API
(`GET/DELETE /api/v1/videos/{id}`, `GET /api/v1/videos/{id}/stream`, `GET /api/v1/jobs`, `GET /api/v1/jobs/{id}`,
`POST /api/v1/jobs/{id}/retry`, `POST /api/v1/jobs/{id}/cancel`, `GET /api/v1/jobs/{id}/candidates`,
`GET/PUT/DELETE /api/v1/candidates/{id}*`) serve both project-owned and dataset-owned rows. Ownership is resolved
from the row (`video.dataset_id`, else the job's video, its `search_videos` row or a candidate it produced) and
checked with the same rules as the dataset routes, inside the handler so that membership is decided before the
role:

| Caller | Dataset-owned row | Project-owned row |
|---|---|---|
| Administrator | allowed | allowed |
| Member with the needed role (`dataset_admin` for video delete, job retry/cancel) | allowed | allowed |
| Member without it (e.g. annotator deleting a video) | `403 FORBIDDEN` with `details.required_roles` | unchanged |
| Signed-in non-member, whatever their global role | `404` (`VIDEO_NOT_FOUND` / `JOB_NOT_FOUND` / `CANDIDATE_NOT_FOUND`) | unchanged |
| Anonymous, authentication enforced | `401 UNAUTHENTICATED` | unchanged (legacy stays open) |

`GET /api/v1/jobs` filters instead of refusing: dataset jobs the caller is not a member of are omitted, legacy
project jobs are always returned. A search job whose video was deleted has neither `project_id` nor `video_id`;
it is visible to administrators only and `404` to everyone else. Annotating needs membership, not a write role —
it is the annotator's job. `PUT /candidates/{id}/annotation` now owns the decision with the authenticated
`reviewer_user_id`; the payload `reviewer` is legacy and ignored for signed-in callers.

**Exhaustive adapters.** An adapter that reports `exhaustive` (currently `videojev` and `gemini`) returns every event it
finds: the `max_candidates_per_job` cap does not apply inside the adapter, candidates are ranked by score descending
by the worker, and zero events is a successful job with an empty candidate list (the action does not occur in that
video). Other adapters keep the cap (earliest 12 by start time) and fail a job that yields no candidates.

**Stage progress.** `GET /api/v1/jobs/{id}` also returns `stages` (null until a worker records it) and `server_now`.
`stages` has a fixed shape: `attempt`, `resumed`, `plan` (the stage order for the adapter: `queued, preparing,
scanning, refining, finalizing, clips` for the engine adapter, `queued, analyzing, finalizing, clips` for the
others), `live` (the stage in progress: `stage`, `started_at`, `total`, `done`, `processed`, `skipped`, `failed`,
`cut_s`, `model_s`, `cache_hits`, `oom_retries`, `pass`) and `summary` (per finished stage: `status` of `done`,
`empty` or `interrupted`, `seconds` and the counters). `live` is returned only while the job is `running` and its
`attempt` equals the job's current attempt; otherwise only the summary is returned. `processed` counts windows
scored in this run, `skipped` those replayed from an earlier run on resume, `failed` permanent failures; `cut_s`
is the time spent cutting clips and `model_s` the wall time around the whole per-window call (decoding, feature
cache, OOM retries, GPU). Clients compute elapsed time from `server_now`, not the browser clock, and show an ETA
only for scanning and clips, with at least three windows scored this run.

**Boundary diagnostics.** Each candidate-proposal job stores an internal `diagnostics` object (also returned
additively by `GET /api/v1/jobs/{id}`): `provider_raw_count` (events returned by the model/provider before any
adapter filter), `adapter_validated_count` (events retained after normalization/duration checks), and
`worker_ranked_count` (candidates the worker actually ranked and persisted), plus `adapter_batches`,
`provider_requests`, `exhaustive` and `token_usage` where available. This distinguishes provider omissions from
adapter drops and worker caps without changing the reviewer-facing candidate contract.

Behavioural guarantees of that API (timestamps, unreviewed semantics, error envelope, range streaming) are
tested by the pytest suite (see [TEST_PLAN.md](TEST_PLAN.md) for the current inventory; the four live-Gemini
tests skip when the provider is unavailable). They are the part to carry into the new contract.

## 2026-12-18 Phase 4 update — progress, progressive review and restart controls

- **Batch progress:** `SearchOut` / `SearchDetailOut` include `total_videos`, `done_videos`, `queued_videos`,
  `running_videos`, `failed_videos`, `canceled_videos` (additive: subset of `failed_videos` whose job was explicitly
  canceled), `progress` (0..1 mean job progress; done/failed count 1, queued 0),
  plus `started_at` (earliest claimed job) and `elapsed_seconds` (live while active, frozen at the last finish).
  A canceled row keeps the legacy wire shape `status="failed"` / `error_message="Job canceled"` for backwards
  compatibility; clients distinguish it through `canceled_videos` (empty all-canceled searches still appear under
  `?status=failed`). The web client shows **Canceled** in search history and the search page instead of a generic
  failure, and offers **Retry canceled** / **Retry failed & canceled** without changing the retry endpoint semantics.
- **Progressive candidates:** `GET /api/v1/searches/{id}/candidates` is available while the batch is `queued` or
  `running`; candidates of completed videos are returned immediately (the search UI offers **Review ready
  candidates**, and the review screen polls every 2.5 s while the search is active).
- **Controls:** `POST /api/v1/jobs/{id}/cancel` and `POST /api/v1/datasets/{id}/searches/{search_id}/cancel` stop
  active work; `POST /api/v1/jobs/{id}/retry` and `POST .../searches/{search_id}/retry` restart **failed or canceled**
  jobs/videos and reopen the search (existing finished videos and their candidates are kept). The repository's
  canonical status value for cancellation remains `canceled`.
- **Exports:** `ExportCreate.format` is one of `zip` (default alias of the OpenLABEL bundle), `openlabel`
  (OpenLABEL 1.0.0 bundle: `manifest.json`, `labels.csv`, `openlabel.json`, `README.txt`, `clips/`),
  `activitynet` (adds `activitynet.json`), or `thumos` (adds `thumos.csv`); aliases `activitynet.json`,
  `thumos.csv`, `openlabel.json` and `bundle` are accepted. All files stay inside the single ZIP download.
  `manifest.json` gains `export_format` and `label_polarity_policy`; every item and CSV/OpenLABEL row carries
  `label_polarity` (`positive` for `true_positive`, `negative` for `false_positive`, `unreviewed` otherwise).
  **Since 2026-12-22 (EXP-2), rejected candidates are left out unless `include_rejected: true`;** they then
  keep their clips as negative examples. `ExportCreate` is `{include_unreviewed?, include_rejected?, format?}`,
  both flags default `false`, and `ExportOut` and `manifest.json` report `include_rejected`. An API client that
  relied on the old behaviour must now send `include_rejected: true`. If no candidate matches, the API returns
  HTTP 409 with `EMPTY_DATASET` for zero candidates, `NO_REVIEWED_CANDIDATES` if all are unreviewed,
  or `NO_ACCEPTED_CANDIDATES` if all reviewed candidates were rejected and no unreviewed row qualifies.
  Concurrent requests with the same `(dataset, include_unreviewed, include_rejected, format)` share a
  queued or running export. The worker checks the latest decisions again. If nothing qualifies then,
  the job fails with `NO_EXPORTABLE_CANDIDATES` and the export is marked failed. No ZIP is published
  and no automatic retry is scheduled. No format includes reviewer IDs or names.

## 2026-12-19 audit-remediation update — security boundary, metadata, rate limits and reset delivery

See the authoritative delta blockquotes at the top of this file and `ACCEPTANCE_TEST_REPORT_2026-12.md` §1.2/§10.4. In brief:

| Area | Implemented behaviour | Tests / evidence |
|---|---|---|
| Default profile | `auth_required=True`, docs off unless `VLM_EXPOSE_API_DOCS=true`, Alembic authority (`auto_create_schema=false` in `.env.example`/launchers), `VLM_API_TOKEN` empty by default | `test_security_matrix.py`; security probe evidence |
| Legacy routes | `/projects*` + project-owned shared resources require a signed-in manager; anonymous → 401; annotator → 403; static token = API administrator only | `test_dataset_authz.py::test_project_owned_rows_require_a_manager_session`, matrix |
| Public metadata | health → dialect only; adapters/media auth-required; no executable path in media payload | matrix + health/source checks |
| Abuse controls | sliding window on login/reset/refine (`429 RATE_LIMITED`, `Retry-After`); three security headers on all responses | `test_rate_limit.py`, matrix header assertions |
| Reset gap | without email delivery `POST /auth/password-reset/request` → `501 EMAIL_DELIVERY_UNAVAILABLE`; with it, a neutral `202` answered before any lookup and an emailed link; Admin single-use links remain functional; dev log flag explicitly local-only | `test_auth_refresh_reset.py`, `test_password_reset_links.py`, `test_email_delivery.py` |
| Adapter truth | `videojev` availability requires `video_grounding` + `torch` + config; unavailable version string honest | `test_videojev.py` |
| Dependency | Vite `7.3.8` (from `7.3.7`), lockfile updated; 0 audit findings at upgrade | `package.json`, `package-lock.json`, frontend build, final report |
