# Architecture — v1.2 target and current state

**Date:** 2026-11-12 · **Status:** target for the v1.1 requirements; current repository implements a narrower
slice · **See also:** [DESIGN_DESCRIPTION.md](DESIGN_DESCRIPTION.md), [API_CONTRACTS.md](API_CONTRACTS.md),
[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

## 1. Drivers

| Driver | Consequence |
|---|---|
| Detection can take hours (NFR-3) | Search and export are asynchronous jobs; HTTP only enqueues |
| Videos may contain faces (NFR-8) | Self-hosted detector by default; cloud API only with written approval; media only through authenticated routes or the media-only session cookie |
| Roles are global, access is per dataset (CE-2) | Authorization on every route; dataset scoping for Dataset Administrators |
| The model may change (NFR-6) | One `GroundingBackend` interface; model pinned per `ModelConfig` |
| 12 GB VRAM available, 24 GB maybe | Windowed processing, low-VRAM profile, quantisation |
| Distributed team, 7 sprints | Modular services, Docker Compose, stable contracts |

## 2. Target architecture

```mermaid
flowchart LR
    UI["React + TypeScript SPA<br/>auth · datasets · review · export"]
    API["FastAPI backend<br/>auth/RBAC · uploads · searches · exports"]
    Q[("Redis<br/>Celery broker")]
    W["Celery workers<br/>1 job per video"]
    E["Detection engine (library)<br/>VideoJev-4B, optional Gemini verify"]
    DB[("PostgreSQL<br/>users · datasets · searches · candidates")]
    S[("Object storage<br/>videos · clips · exports")]
    M["Email service<br/>invitations · resets"]

    UI -- "HTTPS/JWT or cookie" --> API
    API --> DB
    API -- "enqueue" --> Q
    Q --> W
    W -- "in-process call" --> E
    W --> DB
    W --> S
    API -- "signed URLs" --> S
    API --> M
```

| Component | Responsibility |
|---|---|
| SPA | Sign-in, invitation acceptance, dataset pages, upload with progress, search launch, cross-video review, export, user management |
| API | Authentication, RBAC + dataset scoping, upload registration, search/export job creation, polling, signed media links |
| Queue/workers | Fan out one detection job per video; aggregate search state; persist candidates; cut preview clips |
| Detection engine | `video_grounding/` library: windowed grounding, fusion, completeness flags, resume, optional clip export and Gemini verify, KPI evaluation CLI. Runs in the worker process; no HTTP server |
| PostgreSQL | Metadata, users, assignments, searches, candidates, review state |
| Object storage | Source videos, preview clips, JSON/clip export artifacts |
| Email | Invitations (48 h single-use) and password resets |

**Deployment:** Docker Compose on a single host (API, workers, Redis, PostgreSQL, MinIO, engine with GPU
profile, web build). The engine is a library loaded by the GPU worker; splitting it into a separate service is
not built (see §4).

## 3. Current repository (verified 2026-11-12)

```mermaid
flowchart LR
    UI["React SPA<br/>projects · workspace · review"]
    API["FastAPI<br/>projects/actions/videos/jobs"]
    W["JobWorker process<br/>poll DB queue"]
    A["Adapters<br/>mock · videojev (GPU, worker only)"]
    DB[("SQLite<br/>7 tables")]
    FS[("Local storage<br/>videos · clips · exports")]
    UI --> API
    API --> DB
    API --> FS
    W --> DB
    W --> A
    W --> FS
```

- One API process + one worker process; queue in the database (`UPDATE … WHERE status='queued'`), no Redis.
- **Two lanes in the one worker process** (`python -m app.worker --loop`). Dataset exports never touch the
  model (CPU and disk only, seconds long), so they run on their own thread (`CPU_LANE_KINDS`) and never wait behind a
  proposal job that can occupy the GPU for an hour. Every other job kind (`GPU_LANE_KINDS`, i.e. all kinds not
  listed as CPU, so a new kind defaults to the GPU lane) runs on the main thread, one job at a time, so the
  model is never loaded twice. A lane claims only its own kinds (`claim_next_job(kinds=…)`, still one
  atomic conditional `UPDATE`, so no job can be claimed twice) and each lane has its own claim, heartbeat
  thread and fencing token. Reaping, search-state reconciliation and the storage sweep run on whichever
  lane gets a non-blocking lock first and are skipped by the other lane for that tick; they are safe next to a
  running job (conditional updates, ownership- and age-gated sweep). On SIGINT/SIGTERM both lanes finish their
  current job and exit; if the GPU lane dies, the CPU lane is stopped too. `--once` and `--drain` ignore lanes
  and take any kind.
- **Heartbeat lease** (ADR-0001 amendment). A worker owns a job while `status='running' AND attempts=<value it
  claimed with>` (`attempts` is the fencing token). Every commit of a job (progress, finish, failure) first runs
  a conditional `UPDATE … SET updated_at` on that predicate; zero rows means the job was canceled or reclaimed,
  so the worker rolls back, drops its result and moves on. A daemon thread in the worker also touches
  `updated_at` every `VLM_WORKER_HEARTBEAT_SECONDS`, because the VLM engine can be silent for minutes (model
  load, offloaded windows). Before each claim (on the lane that holds the upkeep lock) the worker **reaps** running jobs whose `updated_at` is older
  than 3 beats: requeued with `error_code=WORKER_LOST`, or failed (export included) when attempts are
  exhausted, so a job that kills the worker every time cannot loop forever. The `videojev` adapter then
  resumes from its per-job engine dir.
- **Cancel** applies to queued and running jobs. A running worker notices at its next progress tick (one engine
  window), so cancel latency is one window, and its late result is never written. A linked export fails with
  "canceled".
- Known limit: `updated_at` is stamped with worker clocks, so several worker hosts need synchronized clocks.
- SQLite with WAL; Alembic migration verified. PostgreSQL-compatible models but untested.
- Local storage behind a `StorageBackend` protocol; generated keys, traversal guard.
- Optional single bearer token enforced in middleware; session auth, global roles, datasets, memberships and
  searches exist in the API (2026-11-19 → 2026-11-26), and the shared legacy routes enforce the dataset boundary
  through `app/access.py` (anonymous → 401, non-member → 404, wrong role → 403). The UI uses datasets and searches only; legacy projects are not shown.
- Media auth: `<video src>` cannot send `Authorization`, so the UI first calls `POST /api/v1/auth/media-session`
  (Bearer-authenticated, idempotent, 204). It sets the `vlm_media` cookie holding the caller's own session token
  (HttpOnly, SameSite=Strict, `Path=/api/v1`, `Max-Age` to the session's `expires_at`, `Secure` only when the
  request is https). Only `GET /videos/{id}/stream` and `GET /candidates/{id}/clip` (`get_media_principal`) accept it:
  Bearer wins, otherwise the cookie is validated exactly like a Bearer token (`principal_for_token`: revocation,
  expiry, deactivation, same `INVALID_SESSION` 401) and then `enforce_video_access` / `enforce_candidate_access`
  apply as usual. Every other route ignores the cookie, so a cross-site request cannot drive any state-changing
  endpoint with it. Logout deletes it and revokes the session. The browser therefore streams with Range requests
  and seeks without buffering the file. The review page diagnoses a failed `<video>` once with a Bearer
  `Range: bytes=0-0` request to tell 401/404 JSON errors from a cookie or codec problem. A plain-HTTP LAN demo
  cannot set `Secure`; the cookie then travels unencrypted on that network, like the Bearer token already does.
  The legacy `VLM_API_TOKEN` middleware mode is separate and still cannot serve media.
- Adapters: `mock` (CI default), `videojev` (real detector, the `video_grounding/` engine with VideoJev-4B, run
  in the worker process only; [ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md)), and
  `gemini` (optional API detector). The unimplemented `qwen2.5-vl` stub was removed from the registry and
  selector; unknown model names are rejected with `UNKNOWN_ADAPTER`. The `videojev` adapter is *exhaustive* (all events kept, zero events is
  success), resumes from a per-job work dir `data/storage/engine/job-<id>/` on retry, and loads the model once
  per worker. `POST /projects/{id}/actions/{id}/jobs` queues one job per video. It also keeps a per-video
  visual feature cache under `data/storage/engine/features/` (see "Visual feature cache" below).
- Export is a ZIP with `manifest.json` + `labels.csv` + `openlabel.json` + clips, optionally `activitynet.json` (format `activitynet`) or `thumos.csv` (format `thumos`); `label_polarity` marks rejected candidates as negative examples and their clips remain (the export job re-cuts each clip from the source video at the item's final interval, so the clip matches the label; the review-time preview clip is not exported). `openlabel.json` is OpenLABEL 1.0.0 (see [DATASET_FORMAT.md](DATASET_FORMAT.md)); a dataset export covers every search in the dataset (`POST /api/v1/datasets/{id}/exports`, Administrators and Dataset Administrators of that dataset only); the legacy project export (`POST /api/v1/projects/{id}/exports`) is unchanged. `dataset_exports` has exactly one of `project_id` / `dataset_id`.

### Visual feature cache

**What.** The worker stores each video window's visual features (the expensive decode + visual-encode step) on
its own disk. A later search on the same video skips that step. Results are identical: verified bit-exact on
180 window predictions and 28 events. The job config hash ignores the cache, so it never blocks a resume.

**Used (cache hit)** when the worker runs a search on a video that an earlier search already processed with the
same model and sampling settings:

- adding a new search to a project whose videos were already searched;
- "Run pending searches" over existing videos;
- re-running or retrying a search;
- engine CLI scans with several prompts, which share refine tiles at the same positions.

**Not used:**

- the first search on a video (it fills the cache);
- after changing the model or revision, sampling fps/frames, context, attention implementation, or upgrading
  torch/transformers (the keys change; old entries age out);
- on a different worker host (each host has its own cache);
- after LRU eviction;
- for the same file uploaded again as another video (the cache is per video);
- when `feature_cache.dir: null`.

**Saves vs. does not save.** It saves decoding and visual encoding: on the 8 GB laptop a later search on the
same 5–6.6 minute video took 38.6–45.5% less time in the 2026-11-22 measurements
([`video_grounding/docs/PERFORMANCE.md`](../video_grounding/docs/PERFORMANCE.md)). It does not save per-search
scoring, refine tiles at new positions, clip cutting, or backend preview extraction.

**Where and how big.** `data/storage/engine/features/video-<id>/` in the product (engine CLI:
`~/.cache/video_grounding/features`). Measured: one 8-prompt search of a 307 s cooking video left 1.9 GB
(15 coarse windows and 50 refine tiles, about 29 MB per entry); size grows with video length and with the
number of refine tiles. The cap is global across all videos (`feature_cache.max_gb`, default 50)
and evicts the least recently used entries.

**Deletion.** Deleting a video or a project removes its features and its `engine/job-<id>/` work dirs. Deleting
a search keeps the video's features (other searches use them). Deleting the whole features directory is always
safe: it only costs speed.

**Tests:** 234 backend (pytest; 233 passed and 1 skipped without `GEMINI_API_KEY`, this count is current as of 2026-12-08 and on Windows all of them pass; on macOS the Windows-path case `test_path_for_rejects_traversal[..\\escape.mp4]` fails, as it does on main), 9 vitest spec files (`npm test` in `frontend/` prints the authoritative count), real-ffmpeg smoke 26/26; adapter tests use a fake engine (`backend/tests/test_videojev.py`), the engine has its own tests (`video_grounding/tests`). The real model ran through the API and worker on the RTX 3070 laptop on 2026-11-22: two videos, two prompts each, with video and project deletes clearing the feature cache (`video_grounding/docs/PERFORMANCE.md`).

## 4. Gap and migration plan

| Target element | Current | Migration |
|---|---|---|
| PostgreSQL | SQLite | Keep models portable; add Compose service; run migrations; test |
| Redis + Celery | DB queue | Introduce Celery only if throughput/parallelism demands it; otherwise keep DB queue as a documented simplification (decide Sprint 3) |
| Object storage | Local FS | Implement `StorageBackend` for S3/MinIO; signed URL issuance belongs to the API |
| Users/roles/invitations | Bearer token | **Partly done (2026-11-19/25):** `users`, `user_sessions`, `invitations`, global roles and the RBAC guards exist; the shared legacy routes enforce the dataset boundary. Remaining: frontend sign-in screens, password reset and user deactivation (R-18 for signed media) |
| Dataset/Search domain | Project/Action | **Mostly done (2026-11-20/26, frontend 2026-12-08):** `datasets`, `dataset_memberships`, `searches` and `search_videos` exist alongside the untouched `projects`/`action_definitions`/`processing_jobs`; videos carry a nullable `dataset_id`, candidates a nullable `search_id`. The SPA now creates datasets (name only), lists them, launches searches, reviews and exports by dataset. Remaining: the data migration for existing rows, a per-search export scope, and the SPA's use of the newest backend pieces (candidate paging, thumbnails, membership revocation — it still polls legacy `/jobs/{id}` for per-video progress) |
| Detection engine | `videojev` adapter in the worker (in-process) | Separate engine service + Gemini backend only if GPU hosting must be split from the worker |
| JSON export | ZIP/CSV | New async export job writing the schema in Design §9 |
| Media auth | Token or open | **Done for session auth:** media-only HttpOnly cookie on the two media routes (see §3 "Media auth"). Signed URLs would be needed only for CDN/object-storage delivery; the legacy `VLM_API_TOKEN` mode is unchanged |

## 5. Key flows (target)

### 5.1 Search fan-out

1. `POST /api/datasets/{id}/searches` validates access and creates `Search(status=queued)`.
2. API enqueues one job per video (Celery) and returns `202 {search_id}`.
3. A worker calls the engine in-process for each video (`videojev` adapter; progress callback updates the job),
   receives events, writes candidates and cuts preview clips. Next to the float progress the engine emits typed
   stage events (`StageEvent`: preparing, scanning, refining, verifying, finalizing); the worker records them with
   the backend's own `finalizing` (candidate rows) and `clips` stages in `processing_jobs.stages_json`, in the same
   fenced commit as the progress write (at most about once a second, always at a stage change), so a cancel still
   surfaces through the progress checkpoint. Engine stage events are emitted outside any retry loop, never from
   the model backend.
4. Search state aggregates child jobs; partial failures are reported per video (NFR-9).
5. The client polls `GET /api/searches/{id}`.

### 5.2 Review

`GET /api/searches/{id}/candidates` returns one paginated list across all videos with filters (video, review
status, confidence). `PATCH /api/candidates/{id}` stores final timestamps, `accepted/rejected`, reviewer and
time; raw proposal values are never overwritten.

### 5.2.1 Frame-accurate review

Reviewers set bounds on frames and what they see as frame *n* must be frame *n* of the exported clip.

- **Frame index (probe time).** `FFmpegMediaProbe` also runs a demux-only pass (`ffmpeg -i SRC -map 0:v:0 -c copy -copyts -f framemd5 -`, no decoding, timeout 180 s) and `app/services/frame_index.py` checks the packet timestamps. A video is *frame-accurate* when it is MP4/MOV/M4V and **every frame's time is within 0.25 frame of `i / rate`** for a single rate (a nominal rate such as 24000/1001 or 25 when the least-squares rate is within 5e-4 of it, else the fitted one), the first frame included (so it starts at 0 ≤ t < 0.25 frame; a negative start is refused). That absorbs real encoder jitter and a slow drift (the demo lecture video drifts 2.8 ms over 89,606 frames) while rejecting variable-frame-rate files; 0.25 frame leaves half of the 0.5 frame margin of `frame_at` and of seeking to frame centres. Then `videos.fps` is the exact rate (the log-parsed value is rounded to two decimals, which drifts ~7 frames in 30 minutes at 23.976) and `videos.frame_count` is the number of frames; otherwise `frame_count` is `NULL` and the fps keeps the logged value. The pass never fails an upload. `python -m app.reprobe_frames [--all]` fills in videos probed before it existed (idempotent).
- **One conversion rule**, identical in `backend/app/frames.py` and `frontend/src/lib/frames.ts` (a shared fixture test pins both): `frame_at(t) = floor(t·fps + 0.5)` and the edge of frame *n* is `n/fps`, stored with three decimals. Round-to-nearest, because the stored edge is up to 0.5 ms off `n/fps` and flooring maps a third of the frames wrong. An interval `[start, end)` holds frames `frame_at(start) … frame_at(end) − 1`; the UI shows the last one as the end.
- **Annotation PUT** snaps a correction to frame edges, clamps the last frame to `frame_count − 1`, rejects an interval with no whole frame (422) and stores no correction when the snapped frames equal the proposal's frames (model proposals are on a 0.5 s grid, not on frame edges; an untouched candidate must not turn into `corrected`). Bounds saved before this existed are not migrated; they snap when saved again.
- **Export cut** (`FFmpegClipExtractor.extract_frames`): frames are chosen by their *original* timestamps, not by trusting `-ss` precision. `-copyts -ss (A−1) -t (B−A+2)` before `-i` only narrows what is read; `select='gte(t,A)*lt(t,B)'` with `A = (first−0.5)/fps`, `B = (last+0.5)/fps` keeps exactly frames `first…last` for any frame whose time is off by less than half a frame; `setpts=N/fps/TB` restamps them on the exact grid so the encoder cannot duplicate or drop one; audio is trimmed to the same edges (`atrim`) and restarted at zero. It uses only options that exist in ffmpeg 4.4 through 9 (`-vsync` was removed in 9, `-fps_mode` is missing in 4.4). A ground-truth test cuts every case from sources whose frames carry their own index (23.976, 25, 29.97, 30 fps, plus jittered/drifting stamps) and checks the decoded clip frame by frame; it has been run on ffmpeg 4.4.5, 8.0 and 9.0. Seconds-mode videos keep the plain `-ss/-t` cut.
- **Review UI.** A frame-accurate video can be reviewed in *Frames* (default) or *Seconds* (a segmented control, remembered per browser); the PUT snaps to frames either way, so a bound typed in seconds is shown snapped after saving. Frame mode is on when `frame_count` is set and *Frames* is chosen; the page shows the frame from `requestVideoFrameCallback` (`mediaTime`) or `currentTime` and seeks to a frame's centre `(n+0.5)/fps`. **Previous Frame / Next Frame** and **Set Start / Set End = Current Frame** controls mirror the `,`/`.`/`[`/`]` keys (Shift steps ten frames). Other videos keep the seconds UI unchanged. The full source stays visible before and after the proposal; an explicit **Play selected interval** / **Play full context** scope controls whether `timeupdate` pauses and rewinds at the selected `end_seconds` or lets the whole video play. Limits: the preview clips are re-encoded from `proposal − 1 s`, so frame numbers exist only on the full video (the clip view switches to it); VFR and non-MP4 videos stay in seconds mode.

### 5.3 Export

`POST /api/exports` → `202`; worker collects accepted (and optionally rejected) annotations, re-cuts each clip at
its final interval (corrected bounds, else proposal; no padding, no length cap; a failed cut leaves that item
without a clip and does not fail the export), writes JSON (schema in Design §9) to object storage; `GET /api/exports/{id}` exposes status + signed
download URL.

## 6. Failure handling

| Failure | Behaviour |
|---|---|
| Engine unavailable / model OOM | Job retried with fewer frames (ENG-11); after retries, per-video failure reported; search completes partially |
| Window failure | Window marked coverage gap; search flags it (ENG-4) |
| Worker crash | Job journal resumes finished windows (ENG-9); search can be retried |
| API rate limit (Gemini 429) | Only if engine verify is on (off in the `videojev` adapter); exponential backoff with a daily budget guard |
| Upload invalid | 4xx with error envelope; file not retained |
| Session expiry during review | Client keeps unsaved edits and replays after re-authentication (NFR-13) |

## 7. Security architecture

- TLS everywhere; http-only cookies or short-lived JWT with refresh rotation (decision pending).
- Passwords hashed with **PBKDF2-HMAC-SHA256** (260,000 iterations, per-user salt; implemented in `backend/app/security.py`); invitation tokens stored hashed, single-use, 48 h. Opaque 256-bit session tokens are stored hashed.
- RBAC middleware + per-dataset authorization; deny by default.
- Media routes accept a media-only session cookie (session auth); signed, short-lived URLs only if media moves behind a CDN; no public object buckets.
- Upload validation: extension + MIME + container signature + size + duration + probe.
- Secrets only in environment/secret store; Gemini key never in Git.
- Audit-relevant fields: `created_by`, `reviewer_id`, timestamps; deletion cascades; users deactivated not deleted.

## 8. Scaling path

1. More workers (Celery) and a second GPU engine instance.
2. Object storage + CDN for signed media.
3. Read replicas for review-heavy datasets.
4. Batch scheduling per dataset to respect API quotas.

## 9. Open architectural decisions

Auth scheme (cookie vs JWT) · stack migration scope (Celery/Redis/Postgres/MinIO vs keep DB queue for MVP) ·
engine deployment target (12 GB laptop vs 24 GB GPU vs API) · signed-URL issuer (API vs storage) · retention
policy.
