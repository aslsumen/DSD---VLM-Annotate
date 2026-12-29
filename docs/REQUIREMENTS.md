# Requirements Definition — working repository copy

**Project:** VLM Annotate · **Customer:** Visage Technologies (Gordan Kreković)
**Version:** 1.5 (repository working copy, not the team submission) · **Updated:** 2026-12-29 · **Requirement basis:** team Requirements Definition v1.4 (2026-12-22). Implementation notes use `main` at `c3b904c`; they are code/document review, not a release acceptance run. The team PDF and any later approved decisions remain authoritative.

> **What v1.5 changes.** Requirement texts follow the team's v1.4: DS-6, PR-3, PR-4, DET-5, DET-6, REV-6 and EXP-5
> added; independent annotations without override; rejected candidates optional in the export; emails through the
> customer's SMTP server; MVP scope listed in §9. Status letters describe `main` on 2026-12-22 (code review only,
> no tests re-run). Source codes **CM4** (customer) and **SM** (supervisors) are the 2026-12-18 meetings.
>
> **Why v1.2 exists.** CE-2 answers four questions left open in v1.1: Dataset Administrators may invite users;
> roles are global; accounts are email-only; and the workflow is explicitly non-continuous. No customer
> approval is claimed for anything not written in the emails.

Priority scale: **Must** = MVP · **Should** = after the MVP works · **Could** = if time allows.
Source codes: **CP** customer proposal · **CM** meeting 2026-10-30 · **CM2** later customer meeting cited by the team v1.4 (date/record to confirm) · **CM3** meeting 2026-12-04 (as recorded in `REVIEW_API_CONTRACT.md` §9) · **CM4** customer meeting 2026-12-18 · **SM** supervisor meeting 2026-12-18 · **CE-1** email 2026-11-05 · **CE-2** subsequent customer reply · **CE** customer email, number unspecified · **T** team. The authoritative CM4/SM minutes and any later scope approval are not in this repository; the PO must link them before sign-off. These labels do not establish an unrecorded decision.

> **What v1.3 changes.** REV-3 and REV-5 replace the team v1.2 rules "decisions are final" and "one reviewer per
> video" with reversible decisions, candidate-level ownership and authorized overrides. The 2026-12-18 post-Beta
> contract update makes annotations **independent per signed-in reviewer** (no cross-user projection/override;
> latest saved annotation wins at export); see [REVIEW_API_CONTRACT.md](REVIEW_API_CONTRACT.md).
>
> **What v1.4 changes.** The status column is re-baselined after the 2026-12-19 independent audit and remediation:
> fail-closed session auth/RBAC, rate limiting, hashed passwords, lockout, inactivity, invitations and
> admin-generated reset links are implemented and tested; email delivery through the deployment's own SMTP server
> was added on 2026-12-22 (off by default). `USR-7`
> (existing-user role changes/deactivation) was added on 2026-12-21. Export behaviour includes every reviewed candidate (rejected →
> `label_polarity: negative`) rather than an accepted-only literal reading; that product decision is recorded as
> partial against the original wording for customer sign-off. No product-footage/full 53-video/20–30-minute
> validation is claimed.

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

## 1. Purpose, context and terms

VLM Annotate is a web application that uses zero-shot VLMs to find events described in plain language in
videos. The model proposes candidate events with timestamps; a person reviews them, adjusts the timestamps and
accepts or rejects them. The result is a labelled dataset exported as JSON for training downstream models.

**Terms**

- **Dataset** — a collection of videos uploaded for one use case.
- **Search** — one prompt run over all videos of a dataset; a dataset can have several searches.
- **Event** — an action/situation with a start and an end.
- **Candidate** — a proposed segment awaiting review.
- **Annotation** — a reviewed candidate (accepted or rejected) with its final timestamps.
- **Zero-shot** — detection from the text prompt without training on the target event.

**MVPs:** the complete loop **sign-in → dataset → prompt → detection → review → JSON export**.

## 2. Users, roles and permissions

Accounts are created **only by invitation**. There are two base roles and one optional role; the Viewer role
was removed. **Roles are global** (CE-2): a person has one role across the platform. A Dataset Administrator
who must annotate a dataset they do not manage uses a separate account with the global Annotator role.

| Role | Goal | MVP |
|---|---|---|
| Administrator | Manage users, roles and all datasets | Yes |
| Dataset Administrator | Manage only datasets they uploaded or were assigned; assign annotators to them | Should (after the MVP works) |
| Annotator | Review candidates and validate annotations in assigned datasets | Yes |

| Functionality | Administrator | Dataset Administrator | Annotator |
|---|---|---|---|
| Invite users | Yes | Yes — Annotators and Dataset Administrators, within their own datasets | No |
| Change roles / deactivate accounts | Yes | No | No |
| See the list of users (Users page) | Yes — every account | Yes — Dataset Administrators and Annotators, read-only | No |
| Assign datasets to users (incl. Dataset Admins) | Yes | Yes (datasets they manage) | No |
| Assign annotators to datasets | Yes | Yes (only datasets they can access) | No |
| Search datasets by name | All | Own scope | Assigned only |
| Create datasets | Yes | Yes | No |
| Delete datasets | All | Own scope | No |
| Upload videos | Yes | Yes (own scope) | No |
| Define prompts / initiate VLM processing | Yes | Yes (own scope) | No |
| Access datasets | All | Own scope | Assigned only |
| Review candidates / adjust timestamps / edit metadata | Yes | Yes (own scope) | Yes |
| Change or clear own review decision | Yes | Yes (own scope) | Yes |
| See, change or clear another user's review decision | No | No | No |
| Export validated datasets | Yes | Yes (own scope) | No |

## 3. Functional requirements

Status column: **I** implemented in the current repository · **P** partial · **N** not implemented.

### 3.1 Datasets and videos (DS)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| DS-1 | Administrator or Dataset Administrator uploads videos into a dataset; only **MP4** is accepted. Annotators cannot upload | Must | CP/CM/CE | **P** (the UI restricts selection to MP4, but the backend accepts additional containers; align the API with the requirement or obtain an approved scope change) |
| DS-2 | Dataset = collection of videos, named after its use case; list of its videos | Must | CM/CE | **P** (`Dataset` entity + `GET /datasets/{id}/videos`; the name is free text and `use_case` was dropped in Design v1.2, so "named after its use case" is a convention, not a field) |
| DS-3 | User selects a dataset as the target of a search | Must | CM | **I** (a search is created against `dataset_id`; the SPA's new-search screen picks the dataset and runs the prompt over its ready videos) |
| DS-4 | Accept videos **up to 5 minutes** | Must | CM | **I** (limit is higher) |
| DS-5 | Accept videos **up to 30 minutes**; longer videos may be split | Could | CP/CM | **P** (limit configured; not validated on real 30-min footage) |
| DS-6 | A video belongs to exactly one dataset; to reuse it, upload it again under another file name | Must | CM2 | **P** (uploads create separate dataset-owned records, including for the same filename and bytes; renaming is not enforced. Confirm whether renaming is a required restriction or user guidance; acceptance pending) |
| DS-7 | Adding videos to a dataset with searches asks for confirmation; every existing search then runs on the new videos only, keeping earlier results | Should | CM2 | **P** (a manager can manually extend each search to newly added videos; existing results and search configuration are preserved. Upload-time confirmation and automatic extension of all applicable searches remain absent) |

### 3.2 Prompts (PR)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| PR-1 | Administrator/Dataset Admin writes a free-text prompt describing a temporal event; several prompts can be run on the same dataset, each a separate search | Must | CP/CM/CE | **I** (`Search` entity: `searches.prompt` + auto `title`, one row per prompt run over a dataset, with per-video `search_videos` fan-out and aggregated status) |
| PR-2 | Edit a previous prompt and run it again on the same dataset | Could | T | **P** (the prompt is stored per search and a new search reuses it; editing a stored prompt is not offered) |
| PR-3 | Show a short title for a long prompt, generated or typed; full prompt on demand | Could | CM2 | **P** (automatic and manually entered titles exist by code inspection; acceptance verification pending) |
| PR-4 | Improve prompt: the system rewrites it (Gemini) with a default instruction the user can override; apply or discard | Could | CM3/CM4 | **I** |

### 3.3 Detection (DET)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| DET-1 | Zero-shot detection without training a model for the event | Must | CP/CM | **P** (real `videojev` adapter + WSL2 GPU engine integrated; 40 s real web smoke passed 2026-12-18; matched 40/20/30 s real GPU KPI samples measured; 53-video 2026-12-04 result is historical reference only: coverage 0.903 cooking / 0.895 driving, IoU≥0.3 recall 0.863/0.475, not rerun; product footage and full 24 GB rerun not validated; Charades-STA reference only) |
| DET-2 | Each candidate has start/end timestamps in the video, in minutes and seconds | Must | CP/CM | **I** (stored in seconds; UI formats) |
| DET-3 | Search runs in the background; user sees queued/running/done/failed and can leave the page | Must | CM/T | **I** (per-video jobs + dataset search fan-out with aggregated/history status, staged progress, cooperative cancel, retry/restart and progressive review; UI polls via HTTP, no SSE; verified by `test_searches.py`, `test_job_stages.py`, `test_phase4_progress_controls.py`, browser QA) |
| DET-4 | Confidence score shown when available; candidates sortable by it | Could | T | **I** (score stored/sorted) |
| DET-5 | Show progress per video and search; candidates of finished videos can be reviewed while the rest run | Must | CM4 | **I** |
| DET-6 | Cancel a queued or running search and retry it; the self-hosted model continues from saved progress. No separate pause button | Must | CM4 | **P** (completed videos are preserved and retry creates replacement jobs; VideoJev checkpoints are job-specific, so continuation of completed inference windows across replacement jobs is not demonstrated) |

### 3.4 Review (REV)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| REV-1 | Candidate preview: thumbnail and playback at the candidate timestamps | Must | CP/CM | **I** (server thumbnail route; Play selected interval vs Play full context with enforced bounds, frame stepping and synced timeline; preview clip adds context only in the separate preview mode; `test_frame_review_api.py`, `test_security_matrix.py`, browser QA) |
| REV-2 | Adjust start/end timestamps | Must | CM | **I** (corrected boundaries) |
| REV-3 | Accept or reject each candidate. The decision is **reversible**: it can be changed, or cleared to return the candidate to unreviewed (a cleared candidate is not a rejection) | Must | CP/CM/CM3 | **I** (as true/false positive; vocabulary alignment pending) |
| REV-4 | Show reviewed/remaining counts | Should | T | **I** |
| REV-5 | **Independent annotations.** Each user, including administrators, saves their own decision per candidate and sees, changes and clears only their own. Concurrent edits of the same decision must not silently overwrite each other | Must | CM4 | **I** (2026-12-18 implementation: composite unique, annotation clocks, caller-scoped projection; verified by `test_independent_annotations.py`, `test_review_ownership.py`, `test_security_matrix.py`, browser QA; exports consolidate latest saved `reviewed_at`, tie-break highest id) |
| REV-6 | Playback in step with the timeline; footage before and after the event; frame-by-frame steps | Must | CM4 | **I** |

### 3.5 Export and video metadata (EXP)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| EXP-1 | Export a dataset's annotations (Admin/Dataset Admin) as a ZIP with OpenLABEL 1.0.0 (primary), CSV, manifest and clips; latest saved decision per candidate (not a majority vote) with the number of annotations, no reviewer names; unreviewed only on request | Must | CM/CE/CM2/CM3/CM4 | **I** |
| EXP-2 | The user can include rejected candidates as negatives; left out by default | Could | T/CM2/CM4 | **P** (rejected candidates are always exported as `negative`; the option is on `feat/export-rejected-optional`, not merged) |
| EXP-3 | Automatic video summary and keyword tags for search/filter; may be included in export | Could (not MVP) | CM/CE | **N** |
| EXP-4 | Review/edit summary and tags | Could (lowest) | CE-2 | **N** |
| EXP-5 | Additionally export as ActivityNet-style JSON or THUMOS-style CSV | Could | CM4 | **I** |

### 3.6 Semantic search (SRCH)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| SRCH-1 | Find videos by scene description without precise timestamps (depends on EXP-3) | Could | CM | **N** |

### 3.7 Users and access (USR)

| ID | Requirement | Priority | Source | Status |
|---|---|---|---|---|
| USR-1 | Personal account; **sign in with email** (no username, CE-2) | Must | CE/T | **I** (login/session API and the SPA's sign-in / invitation-acceptance / forgot-password screens; invitations are emailed when `VLM_EMAIL_BACKEND` is set, otherwise the inviter shares the link) |
| USR-2 | Two base roles with the permissions in §2; **roles are global** | Must | CM/CE | **I** (global `administrator`/`dataset_admin`/`annotator` enforced on the auth, dataset, search and — since 2026-11-25 — shared legacy video/job/candidate routes; the SPA hides actions by role but the server is the authority) |
| USR-3 | Administrator assigns datasets to any user; users see only assigned datasets | Must | CM/CE | **P** (assign and remove from the dataset page; annotators filtered) |
| USR-4 | Dataset Administrator: almost all rights within own datasets; sees all annotators; assigns only within own datasets; **may invite users (CE-2)** | Should | CE-2 | **P** (create dataset, invite, add and remove annotators in the UI) |
| USR-5 | Administrator (and Dataset Admin) enters email + role; system sends a single-use invitation; person sets password; account created | Must | T/CE-2 | **I** (single-use 48 h token, invite and accept in the UI; since 2026-12-22 the invitation is emailed through the deployment's own SMTP server when `VLM_EMAIL_BACKEND` is set, with the link still shown once as a fallback; without it the inviter shares the link; `test_email_delivery.py`, browser QA `--email`) |
| USR-6 | Password reset by email | Should | T | **I** (Admin-generated single-use links and `#/reset-password/<token>` UI; 30 min, shared password policy, burns other open links, revokes all sessions. Since 2026-12-22, with `VLM_EMAIL_BACKEND` set, **Forgot password?** emails a link to active accounts; the `202` answer is identical for unknown addresses and sent before any lookup. Without email the request returns **501 `EMAIL_DELIVERY_UNAVAILABLE`** and no orphan token is minted; `test_password_reset_links.py`, `test_auth_refresh_reset.py`, `test_email_delivery.py`, browser QA `--email`) |
| USR-7 | Deactivate a user | Should | T | **I** (2026-12-21: Administrator-only `PATCH /auth/users/{id}` and Users page **Change role** / **Deactivate** / **Reactivate**; deactivation revokes every session and open reset link, and sign-in answers `403 ACCOUNT_DISABLED`; memberships and review decisions are kept; an Administrator cannot change their own account and the last active Administrator is protected; `test_user_management.py`, `users.test.ts`, browser QA `--dataset-ui`) |

## 4. Non-functional requirements

| ID | Requirement | Target / validation | Priority | Status |
|---|---|---|---|---|
| NFR-1 | Desktop browsers Chrome, Firefox, Edge | Acceptance run in each | Must | **P** (current automated evidence is Playwright Chromium desktop 1280×720/1440×900; Firefox evidence exists only as limited earlier spot checks; Edge not run) |
| NFR-2 | Review usable on smartphone | Chrome Android + Safari iOS | Could | **P** (responsive 390×844 verified in headless Chromium with ≥44 px touch targets and no overflow; physical Android/iOS devices not tested) |
| NFR-3 | Search results within 24 h | Timed batch on the reference dataset | Must | **P** (real 40 s GPU smoke completed in 197.5 s and a real 600 s `long_10min` API+worker search in 334.9 s; the 20/30-minute and full 53-video GPU rerun were not executed in Dec 18–19, so a product-scale 24 h target remains unverified) |
| NFR-4 | Accept HD 720p/1080p | Upload/process 1080p MP4 | Must | **P** (container/size/duration/probe validation implemented; synthetic 720p real-ffmpeg smoke and real sample clips; full 1080p/product-footage validation not evidenced) |
| NFR-5 | Detection quality measured by KPIs defined before testing | KPI report on a labelled set | Must | **P** (2026-12-04 53-video stored historical reference: coverage 0.903 cooking / 0.895 driving against 0.85; driving chance 0.67, review load 59%; IoU≥0.3 recall 0.863/0.475; current Dec 18–19 real matched-sample KPIs + long_10min are stored; full rerun and product footage not done; see `MODEL_EVALUATION.md`, `docs/benchmarks/latest_benchmarks_summary.json`) |
| NFR-6 | Model replaceable without changing the workflow | Same search with two models; adapters documented; read-only benchmark view | Should | **P** (plug-and-play adapter protocol with `mock`, `gemini` and `videojev`; honest runtime availability; real matched sample evaluated for VideoJev and Gemini; a controlled same-full-search swap on product footage was not run. `VideoJevAdapter` reports unavailable when `video_grounding`/`torch` are absent) |
| NFR-7 | Candidates from all videos of a dataset in one filterable list | Review ≥ 20 videos from one list | Could | **I** (one list across the dataset's videos, filterable by review state/verdict, full `offset` paging; tested for paging/an inserted row; ≥20-video real UI scale not exercised) |
| NFR-8 | Videos/annotations only on customer-approved infrastructure; external AI only with approval | Deployment review | Must | **P** (local storage and configurable local/cloud adapters; signed media access via bearer/cookie; fail-closed auth and legacy route gating implemented 2026-12-19; external Gemini is opt-in via key/adapter. No approved production infrastructure/TLS deployment exists yet; deployment review remains open) |
| NFR-9 | Failed search shows an error and can be restarted | Simulated model failure | Should | **I** |
| NFR-10 | Installable by an outsider from the docs | Clean-machine install | Must | **P** (Windows local workflow scripted + documented; WSL2 GPU recipe documented; clean-machine install with the final commit was not re-executed independently; Docker/production deployment is out of MVP scope) |
| NFR-11 | Passwords hashed; invitation links single-use, expire in **48 h** | Reuse/expire test | Must | **I** (PBKDF2-HMAC-SHA256 password hashing, 260,000 iterations, per-user salt; invitation token hashed, single-use and 48 h expiry; reuse/expiry/password-policy tests in `test_auth.py`, `test_auth_refresh_reset.py`, `test_password_reset_links.py`; the worker emails links when configured, otherwise the inviter shares them manually) |
| NFR-12 | Sign-out from any page; protected pages/API refuse old session | Sign out and retry | Must | **I** (logout revokes the session row, clears media cookie, evaporates local token across tabs; old session token rejected on `/auth/me`, datasets, admin, media; browser QA and `test_auth_refresh_reset.py`, `test_security_matrix.py` pass) |
| NFR-13 | Session expires after inactivity (proposed 2 h); no silent loss of unsaved review changes | Inactivity test | Should | **P** (default 7200 s sliding session; background requests can count as activity. Test idle behaviour on each polling screen and draft recovery after re-authentication on the release build) |
| NFR-14 | After 5 failed sign-ins within 15 min, block 15 min; message does not reveal whether the email exists | Wrong password ×5 | Should | **I** (5 failures in a sliding 15-minute window trigger a 15-minute lock. Each failure expires exactly 15 minutes after it occurs. An unknown email, a wrong password and a locked account all receive the same `401 INVALID_CREDENTIALS` body after one password check. See AT-09 and `test_auth.py`. The route also has a separate rate limit.) |

## 5. Detection engine requirements (ENG-1…ENG-13)

These refine DET-1/DET-2 and are owned by the detection-engine workstream (Design Description v1.1 §6.1).
**Status (2026-11-16): engine code exists (`video_grounding/`, integrated as the `videojev` adapter); per-requirement status not re-assessed. The KPI check on the held-out long-video benchmark (53 videos) was last run 2026-12-04 (Charades-STA is reference only; whether it is in VideoJev's training data is unverified): coverage, the recall KPI, against the 0.85 target is 0.903 cooking (CI 0.858–0.944; chance 0.21, lift +70 points, review load 21%), which meets it, and 0.895 driving (CI 0.858–0.931), which meets it on the number but is weak over chance (chance 0.67, lift +22 points, review load 59%): only turns are clearly above chance, lane changes are at chance, and stop is near chance because its candidates fill the timeline. Boundary diagnostics: IoU ≥ 0.3 recall 0.863 cooking / 0.475 driving, CCR 0.79 / 0.87 vs 0.85; see `video_grounding/docs/EVALUATION.md`.**

| ID | Requirement (short) | Priority |
|---|---|---|
| ENG-1 | Training-free detection with a pretrained video model, no fine-tuning/LoRA/extra heads | Must |
| ENG-2 | Open prompts; several prompts per run, each reported separately; English reference | Must |
| ENG-3 | Return **all** occurrences, including repeated ones | Must |
| ENG-4 | Full coverage: every second analysed by ≥ 1 window; gaps reported | Must |
| ENG-5 | Source timestamps in seconds; correct for VFR/rotation; alignment status exact/estimated/unknown | Must |
| ENG-6 | Complete vs unknown events; review flags with reasons (video edge, window edge, sparse sampling, coverage gap, sound-dependent) | Must |
| ENG-7 | Frame-accurate MP4 clips with configurable margin (default 0.5 s), stored separately; atomic file creation | Must |
| ENG-8 | Keep raw scores + sampling times to re-threshold without re-running the model | Should |
| ENG-9 | Resume interrupted runs without reprocessing finished windows; stable event IDs | Must |
| ENG-10 | Replaceable model and hardware profiles (GPU server, low-VRAM, replay without GPU) | Should |
| ENG-11 | Low-memory fallback reduces frames down to 4 and records it | Should |
| ENG-12 | Offline operation once weights are downloaded; no video leaves the machine | Must |
| ENG-13 | Long videos up to 30 min processed window by window without loading the whole video on GPU | Should |

## 6. KPIs (proposed targets)

| KPI | Definition | Proposed target |
|---|---|---|
| Event recall (coverage) | Share of manually marked events with at least 50% of their duration inside one candidate of the same prompt, on a fully watched sample; not one-to-one, so a long candidate may cover several events | ≥ 0.85 |
| Lift over chance | Coverage minus chance coverage, where chance coverage is what the same candidates would reach with no model signal (the candidates of a prompt circularly shifted by one random offset per event, lengths kept), as defined in the evaluation report; reported next to coverage | To be agreed with the customer |
| Review load | Historical `heldout_bench.py`: sum of per-prompt unions of candidate seconds ÷ video-duration × prompt count. `scripts/benchmark_kpis.py` instead sums candidate durations, counting overlaps more than once. Name the scorer; the values are not interchangeable. | To be agreed with the customer |
| Complete clip rate | Of one-to-one same-prompt matches at IoU ≥ 0.3, the share whose candidate misses at most 2 s at each ground-truth boundary; report numerator and match denominator. This is not a fraction of all ground-truth events or human-accepted candidates. | ≥ 0.85 proposed |
| Boundary adjustment | Actual reviewer changes to accepted candidates' start/end, in seconds; report sample size. Ground-truth boundary error is a separate labelled-set diagnostic, not observed reviewer effort. | Reported |
| Boundary quality (diagnostic): event recall at IoU ≥ 0.3 | Share of manually marked events found one-to-one at temporal IoU ≥ 0.3 (the earlier definition of event recall), on a fully watched sample | Reported, no pass/fail target |
| False candidates on absent prompts | Candidates returned for prompts whose event never happens in the videos (reviewer time wasted) | Reported; target TBD |
| R@IoU 0.3/0.5/0.7, mIoU | Strict boundary overlap; diagnostic only | Reported, no target |
| Labelled precision / human acceptance | IoU ≥ 0.3 matched predictions ÷ all predictions / accepted decisions ÷ reviewed candidates, respectively; different populations and meanings | Reported separately |
| Engine real-time factor (RTF) | For one video × one prompt, engine wall-clock processing time divided by that video’s duration; RTF < 1 means faster than the video duration | Required reporting; target TBD after 10–30 min video measurements |
| Upload-to-candidates latency | Elapsed time from upload completion to candidates and their preview clips being available, or a successful zero-candidate result; includes queueing and backend work | Required reporting; target TBD after 10–30 min video measurements |
| Per-stage processing time | Seconds spent in queueing, model loading, coarse scan, refinement, optional verification, preview extraction and result persistence | Required reporting; diagnostic, no separate target |

The tool is recall-first: it produces data for reviewers, who remove false positives, and boundaries only need about 2 s of tolerance. Coverage is therefore the recall KPI, read next to its chance level and the review load; IoU at 0.3 would count a long candidate that fully contains the event as a miss, so it is kept as a boundary-quality diagnostic. Definitions and the 2026-12-04 measurements are in [the evaluation report](../video_grounding/docs/EVALUATION.md#11-metric-definitions).

For each release measurement record the dataset and ground truth revisions, scorer/version, model and configuration, prompt mode, requested/completed/failed units, missing results, raw counts and evidence location. Aggregate by pooled numerators and denominators, with per-domain values and sample sizes; record unavailable metrics as unavailable, not zero. Compare unrounded values to targets before display rounding. Keep the historical 53-video evaluation, matched short clips and release-specific measurements separate. The proposed targets require customer confirmation; a waiver never changes a failed measurement into a pass.

Worked example: the ground-truth event is "turn left" at 100–104 s. A "turn left" candidate at 95–110 s is covered (4 s of the event inside it). One at 102–120 s is covered (2 s, exactly half). One at 103–120 s is not covered (1 s). A "turn right" candidate at the same time is not covered, because the candidate must belong to the same prompt. By contrast, a candidate at 95–130 s covers the event, but its IoU is 4/35 ≈ 0.11, below 0.3, so the old IoU rule calls it a miss. A candidate spanning the whole video would give 100% coverage, which is why coverage is always read together with review load and chance level.

For speed measurements, use **one video × one prompt per job** and report actual processing seconds and
seconds / video duration for that pair. Do not use multi-prompt job totals or divide them by prompt count to
infer product speed. Record the exact prompt, hardware (GPU/VRAM and CPU/RAM), code/model revision, video
duration/resolution, config, verification setting, model-loaded state and initial video-cache state. Separate
model cold starts, model-warm/cache-empty searches and searches reusing visual features. Report Recall and
complete clip rate under the same configuration. Start processing immediately after upload for the latency
benchmark; report upload transfer and manual delays separately. Report failed jobs and missing preview clips.
For repeated runs of the same pair and state, report sample count, median and p90; for a single observation,
report its individual value without a percentile claim.

Backend job processing time (`finished_at − started_at`) excludes pre-claim queueing and is reported as a
single-prompt job time/RTF, separately from full engine RTF and upload-to-candidates latency. Current measured
pairs, prompts, model/cache states and sample sizes are in [the speed report](../video_grounding/docs/EVALUATION.md#speed-kpis).

*2026-11-16: R@IoU=0.5 ≥ 0.70 dropped as a target. This is an engineering tool, not a research benchmark: candidates only need to land in a reasonable range, because reviewers correct and confirm the span. Whether a span is good enough is measured by the complete clip rate (2 s tolerance per end) and the boundary adjustment.*

## 7. User stories

| ID | Story | Requirements | Priority |
|---|---|---|---|
| US-1 | Build a dataset: create, upload ≥ 3 HD MP4 (~5 min), see the list | DS-1/2/4/5, NFR-4 | Must |
| US-2 | Search for an event: select dataset, prompt, background search with progress, cancel and retry, candidates within 24 h | DS-3, PR-1…4, DET-1/2/3/5/6, NFR-3 | Must |
| US-3 | Review candidates: all videos in one list, preview, adjust timestamps frame by frame, accept/reject, change or clear own decision (independent per user), counter | REV-1…6, DET-4, NFR-2/7 | Must |
| US-4 | Export annotations: choose dataset (and optionally prompt), JSON, optional rejected, optional ActivityNet/THUMOS | EXP-1/2/5 | Must |
| US-5 | Manage access: invite by email + role, assign datasets, reset password, sign out/expiry/lockout | USR-1…7, NFR-11…14 | Must |
| US-6 | Search videos by scene | SRCH-1 | Could |
| US-7 | Review video summary and tags | EXP-3/4 | Could |

## 8. Out of scope

Training models from scratch · real-time detection · advanced semantic search · advanced dataset
administration and large-collection tools · annotation/label reuse across users and datasets ·
administrator-controlled access to sensitive faces · file access history/activity tracking · Viewer role.

## 9. MVP scope for the January 8, 2027 delivery

The following inventory records the team's v1.4 proposed scope, not an independently approved change to the priorities above. **Mandatory:** requirements individually marked Must, including DET-6 and ENG-9, subject to recorded acceptance decisions. **Optional:** Should/Could items not explicitly promoted by an approved decision. **Awaiting confirmation:** whether the listed PR-4, EXP-2, EXP-5, USR-6, NFR-13 and NFR-6 capabilities are January exit gates despite their individual priorities; USR-5 is Must, including invitation email. Record the decision and source before the test session; do not silently promote or waive a requirement. Long-video validation (DS-5/ENG-13) remains deferred and is not a prerequisite for mandatory engine tests.

| Included | Requirements |
|---|---|
| Independent annotations per user; export uses the latest saved decision | REV-5, EXP-1 |
| Review controls: timeline-synced playback, context, frame-by-frame steps | REV-6 |
| Progress, partial results, cancel and retry | DET-5, DET-6 |
| Prompt improvement with an overridable default instruction | PR-4 |
| OpenLABEL export, optional rejected candidates, ActivityNet and THUMOS formats | EXP-1, EXP-2, EXP-5 |
| Invitation and password-reset emails through the customer's SMTP server | USR-5, USR-6 |
| Sign-out after 2 hours of inactivity | NFR-13 |
| Self-hosted VideoJev-4B and Gemini, read-only benchmark view | NFR-5, NFR-6 |

| Not included (future improvements) | Reference |
|---|---|
| Verifier role and conflict resolution | CM4, SM |
| Other aggregation rules (majority vote, averaged boundaries) | CM4 |
| Video assignment among annotators | CM4 |
| Separate pause and resume button | CM4 |
| Running benchmarks from the interface | SM |
| Import of exported annotations | CM4 |
| Cloud GPU deployment | CM4, SM |
| Video summary, keyword tags and scene search | EXP-3, EXP-4, SRCH-1 |
| Validation with 20 to 30 minute videos (accepted, not validated) | DS-5, ENG-13 |

## 10. Assumptions

Videos are single-view RGB; one prompt = one search; a video belongs to one dataset (DS-6); each user has their
own decision per candidate (REV-5); testing uses public datasets; roles are global; accounts are created by
invitation.

## 11. Implementation traceability (summary)

| Requirement group | Current code | Tests |
|---|---|---|
| DS-1/2/3, DS-4/5 | `backend/app/api/videos.py`, `projects.py`; `services/storage.py`, `media.py` | `test_api_videos.py`, smoke |
| PR-1, DS-7 | `models.Search`/`SearchVideo`, `api/searches.py` | `test_searches.py` (fan-out, status aggregation, idempotency request scope, cancel/restart, extension to new videos, candidate paging) |
| DET-2/3/4 | `services/pipeline.py`, `worker.py`, `models.ProcessingJob/Candidate` | `test_flow.py`, `test_worker.py` |
| REV-1…4 | `api/candidates.py` (incl. `GET /candidates/{id}/thumbnail`), `frontend/src/pages/ReviewPage.tsx` | `test_flow.py`, `test_dataset_authz.py` (thumbnail matrix), UI E2E report |
| REV-3/5 (backend) | `api/candidates.py`, `services/review.py`: independent reviewer-scoped annotations and clocks, conditional saves/clears | `test_independent_annotations.py`, `test_review_ownership.py`, `test_review_reversible.py` |
| REV-3/5 (UI) | `frontend/src/pages/ReviewPage.tsx`: caller's decision, conditional save/clear, stale-write recovery; no cross-user override | Browser evidence is historical; rerun independent decisions and stale save/clear on the release build |
| EXP-1/2 | `api/exports.py` (dataset-scoped) + `services/pipeline.py` (ZIP export) — the JSON export still comes from the project ZIP | `test_flow.py`, `test_dataset_export.py` |
| USR-1…5 | `api/auth.py`, `security.py`, `deps.py`, `models.User/Invitation/UserSession` | `test_auth.py` |
| DS-1/2/3 (access) | `api/datasets.py`, `app/access.py`, `models.Dataset/DatasetMembership` | `test_datasets.py`, `test_auth.py`, `test_dataset_authz.py` |
| NFR-8 | generated storage keys, deletion, token | `test_storage.py` |

> The **authoritative submission** for 2026-11-13 is the team's PDF (v1.1 or a regenerated v1.2). This
> repository copy exists so the source stays editable, reviewable and traceable to the code.
