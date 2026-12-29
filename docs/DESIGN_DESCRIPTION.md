# Design Description — working repository copy

**Project:** VLM Annotate · **Customer:** Visage Technologies
**Version:** 1.6 (repository working copy) · **Date:** 2026-12-22 · **Aligned with:** team's Design Description v1.4 (§0) · **Status:** review design (§6.1) aligned with PR #88; D1–D5 and revised REV-5 confirmed by the Product Owner on 10 Dec 2026 ([Judith’s formal confirmation](https://github.com/aslsumen/DSD---VLM-Annotate/pull/91#issuecomment-7571246477))
**Aligned with:** team's Design Description v1.1 (`docs/inputs/2026-11-12/VLM_Annotate_Design_Description_v1.1.pdf`)
and the latest customer reply (CE-2).

> **Read this with the requirements.** The target design below is the team's v1.1 design updated with CE-2
> (Dataset Administrators may invite; roles global; email-only accounts). The **implementation status** section
> is separate and honest: the current repository implements a narrower slice.

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

## 0. Alignment with Design Description v1.4 (2026-12-22)

Where the target design below differs from this section, this section applies.

- **Stack (also final):** React/TypeScript, FastAPI, SQLite with Alembic, a separate worker process and local
  file storage. PostgreSQL, Celery/Redis and object storage are not part of the MVP.
- **Models:** `mock`, `gemini` and self-hosted VideoJev-4B behind one adapter interface, on the team's computers.
- **Review:** independent annotation per candidate and reviewer, no override (§6.1); export uses the latest saved one.
- **Searches:** progress per video, partial results, cancel and retry. No pause button.
- **Accounts:** invitation and reset emails go through the customer's SMTP server; 2 h inactivity limit; 15 min
  block after 5 consecutive failed sign-ins.
- **Pending on `main`:** email delivery, optional rejected candidates in the export and Dataset Administrators
  inviting Dataset Administrators are on unmerged branches; the sign-in lock response still reveals that an
  account exists (NFR-14).

**Future improvements (not in the MVP):** Verifier role and conflict resolution; other aggregation rules; video
assignment; pause/resume button; running benchmarks from the interface; import of exported annotations; cloud GPU
deployment; video summary, tags and scene search.

## 1. Goals and constraints

1. One loop: **sign-in → dataset → prompt → detection → review → JSON export**.
2. Detection is offline and can take hours: never inside a web request.
3. The model is replaceable (API or self-hosted) behind one interface.
4. Videos may contain faces: storage on approved infrastructure, external AI only with written approval.
5. Roles are global; access is scoped per dataset; accounts exist only by invitation.
6. A distributed team must build it in seven sprints with the course deadlines.

## 2. System context

Six external entities, two of them still unresolved:

| Entity | Role | Status |
|---|---|---|
| Vision-language model | Detect events from a prompt: commercial API (Gemini) or open-source (VideoJev-4B/Qwen) | VideoJev-4B is integrated as the first real detector ([ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md)); Gemini verify exists but is off in the product adapter; Qwen-VL is a stub |
| Compute | Runs or calls the model: GPU server, 12 GB laptop, or API | **Open** — 12 GB laptops offered, remote access TBD |
| Server + database hosting | Hosts the app, videos, annotations | **Open** — customer vs university |
| Email service | Invitations and password resets | **SMTP, provided and configured by the deploying organisation** (2026-12-22): the app ships no mail server; `VLM_EMAIL_BACKEND=smtp` plus `VLM_SMTP_*`, a `console` backend for development and a custom-sender hook for HTTP providers. Emails are queued in `email_outbox` and sent by the worker (INSTALLATION_MANUAL §5.3) |
| Video datasets | Test and real footage | Public datasets selected (see `MODEL_EVALUATION.md`) |
| Downstream training | Consumes exported JSON | Customer side, not built |

## 3. Target architecture (v1.2)

```
 React SPA ──HTTPS/JWT──► FastAPI backend ──SQL──► PostgreSQL
     │                        │
     │ signed links            ├── enqueue ──► Redis (Celery broker)
     ▼                        │
 object storage ◄─────────────┴── Celery workers ──in-process──► Detection engine (GPU)
 (videos, clips, export)                                            │
                                                              VideoJev-4B (library)
```

| Component | Responsibility | Proposed technology |
|---|---|---|
| Web client | Sign-in, datasets, upload, search, review, export, user management | React + TypeScript |
| Backend API | Auth/roles, dataset access checks, upload registration, search/export jobs, signed media links | FastAPI (Python) |
| Task queue | Long-running detection and export jobs | Celery + Redis |
| Workers | One detection job per video; call the engine; store candidates; cut preview clips | Celery workers |
| Detection engine | Windowed zero-shot grounding, fusion, flags, clips, KPIs | Python library (`video_grounding/`) loaded by the GPU worker; also a debug/eval CLI |
| Database | Users, sessions, invitations, datasets, videos, searches, candidates, exports | PostgreSQL |
| Object storage | Source videos, preview clips, export archives | MinIO or S3 |
| Deployment | Reproducible single-command setup | Docker Compose |

**Why a separate engine package:** it pins the model, GPU and memory profile; the API process does not import it
(only the GPU worker does); the same package runs on a laptop with a low-VRAM profile or on a GPU server, and CI
can replay recorded outputs without a GPU. It has no HTTP server (removed; the backend owns queueing, review
and export), so a separate engine service is not built.

## 4. Current implementation vs target (honest status)

| Target concern | Current repository (table written 2026-11-12; the Auth, Export and Tests rows are refreshed to 2026-12-08) |
|---|---|
| React SPA | **Exists** (projects, workspace, review) — screens for auth/datasets/searches missing |
| FastAPI API | **Exists**, but domain is Project/Action, not Dataset/Search |
| Celery + Redis | **Not used** — DB-backed queue + single worker process |
| PostgreSQL | **SQLite**; models are PostgreSQL-portable, no deployment tested |
| Object storage | **Local filesystem** behind a `StorageBackend` protocol |
| Detection engine | `mock` adapter is the default (deterministic, labelled); `videojev` adapter runs the VideoJev-4B engine in the worker (opt-in, GPU). Backend tests (fake engine) and engine tests pass; real-model smoke on the 8 GB laptop is pending (2026-11-16). Gemini verify is off in the adapter |
| Auth | **Optional single bearer token**; no users, roles, invitations, sessions *(as of 2026-11-12 — since 2026-11-19 the backend has users, global roles, invitations and sessions; see `docs/API_CONTRACTS.md`)* |
| Review integrity | **Ownership and overrides enforced** since 2026-12-09 (§6.1); `If-Match` is sent by the review UI, which recovers `412` stale writes and permits per-candidate editing |
| Export | **ZIP + manifest + CSV + `openlabel.json`** (OpenLABEL 1.0.0); a dataset-scoped export API exists since 2026-12-08 (`POST/GET /api/v1/datasets/{id}/exports`, covering every search of a dataset) — a per-search export does not |
| Tests | 234 backend (233 run, 1 skipped without `GEMINI_API_KEY`) as of 2026-12-08; frontend unit suite = 9 vitest spec files (`npm test` in `frontend/`, quote the number it prints); real-ffmpeg smoke (26/26) |

**Reuse:** media upload/probe/range streaming, clip extraction, job queue semantics, candidate model with
proposal/preview separation, review API/UX, provenance, error envelope, test harness.
**Replace/expand:** domain model (Dataset/Search), auth/roles/permissions, export format, detector backend,
deployment packaging.

## 5. Data model (target)

| Entity | Key fields | Notes |
|---|---|---|
| User | id, email, password_hash, role, status, failed_sign_ins, locked_until | Global role: administrator / annotator / dataset_admin |
| Invitation | id, email, role, token_hash, invited_by, expires_at, used_at | Single-use, 48 h (NFR-11); inviter may be Admin or Dataset Admin (CE-2) |
| Session | id, user_id, refresh_token_hash, last_activity_at, expires_at, revoked_at | Sign-out revokes; inactivity expiry 2 h proposed |
| Dataset | id, name, use_case, created_by, created_at | Ownership scopes Dataset Admin rights |
| DatasetAssignment | user_id, dataset_id, assigned_by, assigned_at | Composite PK; grants access |
| Video | id, dataset_id, file_name, storage_key, duration_s, resolution, status, summary, tags | `summary`/`tags` empty until EXP-3 (non-MVP) |
| Search | id, dataset_id, prompt, model_config_id, status, created_by, timestamps, error | One prompt per search, all videos of the dataset |
| ModelConfig | id, provider_type, model_name, frame_rate, resolution, parameters | `api` or `self_hosted`; makes KPIs reproducible |
| Candidate | id, search_id, video_id, original_start_s, original_end_s, start_s, end_s, confidence, preview_key, review_version, needs_review, review_reasons | `review_version` increases on every save and clear (§6.1); flags from ENG-6 |
| Annotation | id, candidate_id, verdict, corrected_start_s, corrected_end_s, note, reviewer_user_id (nullable FK), reviewer, created_at, updated_at, review_version | Independent decision per `(candidate_id, reviewer_user_id)` (`uq_annotation_candidate_reviewer`); no own row = unreviewed for that caller. `annotation_clocks` keeps the pair's monotonic version across clear/recreate. Raw times stay on Candidate |
| Export | id, dataset_id, search_id (optional), status, storage_key, include_unreviewed, created_by, timestamps | Async (EXP-1) |

Relations: Dataset 1-N Video/Search/Assignment; Search 1-N Candidate; Candidate N-1 Video; Candidate 1-N Annotations (at most one per reviewer); User 1-N Annotations; User 1-N Sessions,
Assignments, Searches. Deleting a dataset cascades its videos/searches/candidates/assignments; users are
deactivated, not deleted.

## 6. Access control and account lifecycle

1. **Invitation:** Admin or Dataset Admin submits email + role (+ datasets for assignment). A single-use token
   is emailed; the person sets a password; the account becomes active. No username (CE-2).
2. **Sign-in:** email + password. Passwords hashed with **PBKDF2-HMAC-SHA256** (260,000 iterations, per-user salt; implemented in `backend/app/security.py`), not Argon2. Session token is an opaque random bearer token stored hashed (not JWT), with a media-only HttpOnly cookie for playback; sign-out revokes server-side.
3. **Authorization:** every request resolves the user's global role and dataset scope; Dataset Administrators
   act only within datasets they created or were assigned; Annotators only within assigned datasets.
4. **Lockout/session:** 5 failed attempts in 15 min → 15 min block, neutral message (NFR-14); 2 h inactivity
   expires the session (NFR-13); unsaved review edits survive re-authentication.
5. **Deactivation:** Admin sets `status=deactivated`; sessions revoked; history kept.

### 6.1 Independent review annotations and integrity (REV-3, REV-5; replaced ownership overrides 2026-12-18)

Full API contract: [REVIEW_API_CONTRACT.md](REVIEW_API_CONTRACT.md).

- **Identity:** every authenticated reviewer has an independent annotation row keyed by `(candidate_id, reviewer_user_id)`; `reviewer` is only the display name. With a session, both come from the authenticated user, never from the request body.
- **Dataset access** (checked first, authentication enabled): an anonymous request gets `401`; a Dataset
  Administrator or Annotator who is not a member of the dataset gets `404`; an Administrator needs no membership.
- **Isolation:** candidate reads/lists/filters project only the caller's own annotation; another reviewer's decision is never serialized to them. Clearing/changing affects only the caller's row. Administrators and Dataset Administrators review independently too (own row), with no silent override of someone else's decision.
- **Concurrency:** `ETag`/`If-Match` and `review_version` are scoped to one `(candidate_id, reviewer_user_id)` pair and backed by `annotation_clocks`, monotonically updated on each save and clear (no ABA across clear/recreate). A stale same-user write gets `412 REVIEW_STALE_WRITE`; competing same-user first writes get `412` with create-only or `409 REVIEW_CONFLICT` headerless. Different reviewers never block each other's saves.
- **Exports:** latest saved annotation per candidate by `reviewed_at` (`updated_at`), tie-break highest annotation id; `annotation_count` is included without reviewer identity/name.
- **Development:** authentication off maps to legacy rows with `reviewer_user_id IS NULL`; project-owned legacy routes keep their historical open behaviour.

## 7. Search and detection flow

1. User selects a dataset, writes one prompt, launches a search.
2. API validates access, creates `Search(status=queued)`, enqueues one Celery job **per video**, returns the
   search id immediately (202).
3. Each worker passes the video (or a signed URL/path) + prompt to the detection engine in-process, receives
   events, stores candidates with raw times, flags and preview clips.
4. Search state aggregates video jobs: `queued → running → done`, or `failed` with per-video partial results.
5. Review reads candidates across all videos of the search in one list; decisions create, update or
   delete the candidate's Annotation (§6.1).
6. Export runs asynchronously and writes a ZIP (OpenLABEL JSON, CSV, manifest, clips) with every reviewed
   candidate, accepted or rejected; unreviewed ones only with `include_unreviewed=true`. It uses the decision
   saved when the export job runs; later edits do not change an existing archive. With independent reviewers,
   the latest saved decision per candidate by `reviewed_at` supplies verdict, note and corrected bounds, and
   `annotation_count` records how many reviewers annotated it without exposing reviewer identity. Clips are cut
   at the final reviewed bounds (frame-accurate when the source has an exact frame index).

## 8. Detection engine (v1.1 §6.1, adapted)

- **Model:** VideoJev-4B (Apache-2.0, Qwen3.5-4B base, revision pinned in
  `video_grounding/src/video_grounding/adapters/videojev.py`) is the self-hosted detector. **Gemini API** is an
  optional verify stage (`gemini-decision-1`, key supplied by the customer), off in the product adapter (why: §8.1). Qwen-VL is a
  registered stub. Backends sit behind `GroundingBackend`.
- **Pipeline:** probe → 30 s windows / 20 s stride → cut ≤720p window clips → sample 1 FPS (≤32 frames) →
  score curve → map to source time → fuse on a 0.5 s grid with edge weighting → hysteresis (0.25/0.15) →
  `fusion.min_event_score` filter (0.5) → refine candidates at 2 FPS (≤64 frames) with expanding windows →
  optional Gemini verify → completeness flags → clip export → `events.json`. Defaults:
  `video_grounding/configs/default.yaml`.
- **Timestamp integrity:** PTS minus stream start; frame-pair sampling; alignment marked exact/estimated/unknown;
  engine never guesses when probability and timestamp arrays disagree (`AlignmentError`).
- **Resume/idempotency:** window-level SQLite journal; job-local results; stable `event_id` hash; re-run skips
  succeeded windows.
- **Hardware profiles:** `reference_gpu`, `dev_low_vram` (8 GB laptop, `configs/rtx3070.yaml`, CPU offload; OOM ladder lowers the frame count),
  `replay` (CI without GPU).

### 8.1 Why the engine is built this way

Charades-STA numbers below are reference only: it may be in VideoJev's training data (the paper lists TimeLens-100K and TimeLens2-93K; unverified), so they may be in-domain (`video_grounding/docs/EVALUATION.md`).

| Decision point | Choice | Why (evidence) |
|---|---|---|
| Detector | A temporal-grounding model (VideoJev-4B), not a captioning VLM | It returns a per-frame score curve, so boundaries come from scores rather than from text the model writes; it runs on the 8 GB dev GPU with CPU offload (ADR-0007). |
| Long videos | Overlapping 30 s windows, 20 s stride | One model call sees at most 32 frames. Overlap means an event cut by one window edge is seen whole by its neighbour; fusion down-weights window edges. |
| Two passes | Cheap coarse scan (1 fps / 32), then refine only around candidates (2 fps / 64) | The coarse pass decides *where*, refine decides *the boundaries*, so dense sampling is paid only near events. Doubling coarse sampling (0.5 → 1 fps) raised recall 0.598 → 0.672 and halved queries with no event (21.3% → 10.9%). Refining at 4 fps / 120 frames did not help (R1@0.5 0.440 vs 0.486) and cost 1.6× the refine time, so 2 fps stays. |
| Turning a curve into events | 0.5 s grid, hysteresis 0.25 / 0.15, then `min_event_score` | Hysteresis keeps a noisy curve from splitting one action into fragments. Narrower fusion (higher segment threshold, trimming to 50% of peak) made every length bin worse: wide events come from the model scoring a long stretch high, not from fusion. `min_event_score` 0.9 → 0.5 gave recall +8.1 points and cut queries with no event 12.3% → 1.1% for −3.1 points precision; checked on the held-out long videos (3.6 candidates per absent cooking prompt, 8.3 per absent driving prompt, against 9.4 per present driving prompt): kept, but on driving it does not separate present from absent prompts. |
| Verify stage | Optional yes/no check *after* refine that can only remove events | It asks about the final clip, so it judges what the reviewer would see, costs one call per event, and can never move a boundary. Added because of false events on other test sets: on one YouCook2 composite the model proposed 134 false events next to 13 true ones, and absent prompts (actions not in the video) still produced events. Qwen3-VL-4B (offline) fixed the absent prompts but did not help on driving footage. `gemini-decision-1` removed 197/220 false cooking events with 0/26 true ones lost, and all 88 absent-prompt events. |
| Verify default | Off; always off in the product adapter | On driving footage it cost recall (BDD-X: 8/36 true events lost; Nexar crashes: 1/8 kept). On Charades, where every query happens, it removed 35% of false events for −14 points recall. The human reviewer already removes false events, and keeping it off means no footage leaves the machine. |
| Failure handling | SQLite journal per window, stable `event_id`, OOM ladder | Hours-long jobs resume after a crash (a real run killed with `kill -9` at unit 189 resumed from there); an OOM lowers the frame count instead of failing the job. |

## 9. Export format — proposal for the customer (Q4)

The customer asked the team to propose the structure, referencing an OpenLABEL-based example that we do **not**
have in the repository. The team should send this one-page proposal by **2026-11-17** and confirm it before
implementing. Sketch:

```json
{
  "schema_version": "1.0",
  "exported_at": "2026-11-20T10:00:00Z",
  "dataset": {"id": "…", "name": "Warehouse operations", "use_case": "warehouse"},
  "search": {"id": "…", "prompt": "Person opens a door", "created_at": "…"},
  "model": {"name": "videojev-4b", "revision": "…", "provider": "self_hosted", "frame_rate": 1.0},
  "videos": [
    {
      "id": "…", "file_name": "cam01_0915.mp4", "duration_s": 300.0,
      "resolution": "1920x1080", "status": "ready",
      "summary": null, "tags": []
    }
  ],
  "actions": [
    {
      "id": "action_0",
      "name": "Person opens a door",
      "type": "application-defined:door_opening",
      "video_id": "…",
      "intervals": [
        {"start_s": 42.0, "end_s": 47.5, "start_frame": 1050, "end_frame": 1187},
        {"start_s": 120.0, "end_s": 122.0, "start_frame": 3000, "end_frame": 3050}
      ],
      "review": {
        "status": "accepted",
        "reviewed_at": "2026-11-19T15:12:00Z",
        "original_intervals": [{"start_s": 41.2, "end_s": 47.9}]
      },
      "clip": {"file": "clips/cam01_0915_action_0.mp4", "preview_start_s": 41.7, "preview_end_s": 48.0},
      "flags": {"complete": "likely", "needs_review": false, "review_reasons": []}
    }
  ]
}
```

Open points for the customer: reject-as-negative block, whether clips must be included, and whether `type`
strings must match a controlled vocabulary. Exports omit reviewer identity (display name and email).

## 10. API (target)

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/auth/login`, `/logout`, `/refresh`, `/password-reset` | Session lifecycle |
| POST | `/api/users/invitations`, `/invitations/accept` | Invitation flow |
| GET/PATCH | `/api/users`, `/api/users/{id}` | Roles, deactivation |
| GET | `/api/me` | Current user + role |
| GET/POST | `/api/datasets`; `/api/datasets/{id}` | Dataset list/create/detail |
| POST/GET | `/api/datasets/{id}/videos` | Register/upload + list videos |
| POST | `/api/datasets/{id}/searches` | Create a search (prompt) |
| GET | `/api/searches/{id}`, `/searches/{id}/candidates` | Status and results |
| GET | `/api/v1/candidates/{id}` | Candidate detail; `ETag` when reviewed |
| PUT/DELETE | `/api/v1/candidates/{id}/annotation` | Save or clear a decision (§6.1) |
| POST/GET | `/api/exports`, `/api/exports/{id}` | Async JSON export + download |
| GET | `/api/health` | Liveness/readiness |

Conventions: JSON error envelope; pagination envelope (`items`, `total_items`, `current_page`); 202 + polling for
long operations; signed short-lived media URLs; role checks on every route.

The **current implemented API** (`/api/v1/projects`, `/actions`, `/videos`, `/jobs`, `/candidates`, `/exports`)
is documented in `docs/API_CONTRACTS.md`; it will be migrated, not maintained in parallel.

## 11. Non-functional design

- **Privacy:** self-hosted detection by default; API use only with written approval; signed media URLs; no
  secrets in Git; deletion cascades; retention configurable.
- **Security:** hashed passwords, single-use 48 h invitations, server-side session revocation, neutral login
  errors, lockout, role/dataset checks, upload validation, path traversal protection.
- **Performance:** detection offline; API is I/O-light; preview clips pre-cut; pagination; 24 h search target.
- **Reliability:** per-window journal and resume; per-video partial failures; retry/backoff; stable IDs.
- **Deployability:** Docker Compose; documented configuration; health endpoints.

## 12. Open design decisions

| Decision | Options | Depends on |
|---|---|---|
| Detection model | VideoJev-4B chosen as first real detector (ADR-0007); Gemini verify optional/off; Qwen-VL stub | Held-out long videos 2026-12-04: coverage vs the 0.85 target 0.903 cooking (meets it; chance 0.21) / 0.895 driving (met on the number, weak over chance 0.67, lift +22; lane changes at chance); IoU ≥ 0.3 recall 0.863 / 0.475 as boundary diagnostic (EVALUATION.md); Charades-STA is reference only; product-footage validation |
| Compute | Gemini API / 12 GB laptop / 24 GB GPU / AWS | Customer + supervisors |
| Hosting | Customer / university / cloud | Supervisors |
| JSON schema | Team proposal §9 / customer example | Customer (by 2026-11-17) |
| Auth scheme | http-only cookie session / JWT bearer | Team (Sprint 3 planning) |
| Stack migration | keep DB-queue + SQLite + local storage for MVP, or move to Celery/Redis/Postgres/MinIO | Team capacity |
| Review flags in DB | store `needs_review`/reasons or engine-only | Team |
| Email service | ~~SMTP host vs provider~~ **Closed 2026-12-22:** SMTP, configured by the customer | Team / PO |
| Session limits | 2 h / 5 attempts / 15 min | Customer |
| Require `If-Match` on edits of an existing decision (`428` if missing) | after the Beta demo | Review UI sending the header |
| KPI targets | proposed values | Customer |

## 13. Trade-offs recorded

| Decision | Alternative | Why |
|---|---|---|
| Engine as a library in the GPU worker (ADR-0007) | separate engine service over HTTP | One fewer service and no HTTP hop; the engine package still isolates model/GPU settings and replays in CI; API process never imports it |
| Async search + polling | synchronous request | hours-long detection (NFR-3) |
| Global roles | per-dataset roles | Customer preference; simpler authorization (CE-2) |
| Keep raw + final timestamps | overwrite on review | Required for boundary-precision KPI (NFR-5) |
| Reversible decisions | Final once saved | Customer asked for it (4 Dec); annotators must be able to fix their mistakes |
| Ownership per candidate | One reviewer per video | Several annotators can share a video without overwriting each other |
| Version counter as `ETag` | `updated_at` timestamp | Clocks can repeat or go backwards; a cleared and re-created decision must not reuse a token |
| Latest decision only | Review history | Customer request (CM3) |
| English-only UI copy for now | i18n | Team time; customer works in English |

## 14. Changelog

| Version | Date | Change |
|---|---|---|
| 1.0 (repo) | 2026-11-05 | First repository design: project/action vertical slice |
| **1.2 (repo)** | **2026-11-12** | Aligned to team v1.1 + CE-2: global roles, Dataset Admin invitations, email-only accounts, dataset/search model, JSON export proposal, engine service, honest implementation status |
| 1.3 (repo) | 2026-11-16 | Engine is a library in the GPU worker (ADR-0007), `videojev` adapter integrated (real-model smoke pending), pipeline and defaults updated, Gemini verify off in the adapter |
| 1.4 (repo) | 2026-11-22 | §8.1: each engine design decision with the evidence behind it, including why verify runs after refine |
| 1.5 (repo) | 2026-12-09 | Review design aligned with PR #88: reversible decisions, candidate-level ownership, authorized overrides, stale-write protection (§4–§7, §10, §12, §13); replaces the team v1.2 final-decision and video-wide reviewer design |
