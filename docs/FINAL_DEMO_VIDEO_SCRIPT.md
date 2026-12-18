# Final Demo Video Script — VLM Annotate (Session 3)

**Production:** `vlm_annotate_full_demo_subtitled.mp4` (HD, burned-in English subtitles), `vlm_annotate_full_demo_clean.mp4` (HD clean for live voiceover / `.srt`), `vlm_annotate_full_demo_whatsapp.mp4` (≤15 MB, burned-in subtitles), plus `vlm_annotate_full_demo.srt`. All outputs live only in gitignored `eval_results/demo_video/`; no video binaries are committed.

**Regenerate the entire film in one line from the repo root:**

```powershell
node frontend/qa/record_demo_video.cjs && .venv\Scripts\python.exe scripts\build_demo_video.py
```

(On macOS/Linux use `.venv/bin/python scripts/build_demo_video.py`; `build_demo_video.py` runs ffmpeg/libass in WSL from the POSIX `.srt` folder on Windows to avoid libass drive-colon escaping.)

**Honesty label (spoken in Scene 2 and on the timings card):** the recorded UI interaction uses the **explicit mock adapter** so the walkthrough is repeatable and never waits on or silently imitates a model. Every real-model number shown in Scene 3/4 and the export archive facts in Scene 6 come from the Session-2 real GPU, live Gemini and app-export evidence (`eval_results/demo_bundle/`, committed `docs/benchmarks/latest_benchmarks_summary.json`). The Auto-Refine preview in Scene 2 serves the **real cached Session-2 Gemini rewrite** for the 40 s demo clip (`eval_results/demo_bundle/live_short_demo/input/refined_prompt_pair.json`); no live API call is made during recording. No full 53-video rerun, 20-minute or 30-minute long run is claimed.

---

## Section A — Complete Feature Registry

Every implemented feature on the release branch, mapped to its exact UI/API route and the scene where it is demonstrated (or explicitly noted as covered by automated evidence rather than filmed).

| # | Feature | Exact UI route / API endpoint | Video scene / evidence |
|---|---|---|---|
| 1 | Enforced sign-in + optional bearer API token | `#/signin`; `POST /api/v1/auth/login`, `POST /api/v1/auth/bootstrap`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` | Scene 1 live login; preflight 01/01b |
| 2 | Three global roles (Administrator, Dataset Administrator, Annotator); admin-only Benchmarks | Route guards in `App.tsx` / `Shell.tsx`; `require_roles` in API; `GET /api/v1/admin/benchmarks` | Scene 1 roles card + Users; Scene 4 admin-only tab; QA + backend role tests |
| 3 | Single-use invitation links (no mail transport) | Users → Invite user (`POST /api/v1/auth/invitations`, `POST /api/v1/auth/accept-invitation`); `#/invite/:token` | Scene 1 invite dialog + seeded Anna/Bruno; backend auth tests |
| 4 | Single-use password reset link, shown once, 30-min expiry, revokes old sessions | Users → Reset password; `POST /api/v1/auth/users/:id/password-reset-link`, `#/reset-password/:token`, `POST /api/v1/auth/password-reset/confirm` | Scene 1 reset-link modal; browser QA reset flow (mobile) |
| 5 | 2-hour sliding inactivity logout with readable notice | Any authenticated API → `401 SESSION_INACTIVITY_EXPIRED`; Sign-in banner | Scene 5e real short-timeout 401 banner; `session2-audit` + backend inactivity tests |
| 6 | Dataset creation + membership scoping | `#/` and `#/workspace/datasets/:id`; `POST/GET /api/v1/datasets`, `…/members` | Scene 1 dataset membership; Scene 2 dataset page; QA |
| 7 | Real video upload with validation, metadata and progress | Dataset → Upload MP4 (`POST /api/v1/datasets/:id/videos`, multipart) | Scene 2 live 40 s clip upload (`demo_short_40s.mp4`); backend/storage/worker tests |
| 8 | Explicit mock adapter disclaimer; Qwen stub removed; only mock/Gemini/VideoJev selectable | New Search → Detection model (`GET /api/v1/adapters`); warning banners on New Search, Search, Review, Export | Scene 2 live selector + mock warning; Scene 6 mock notice; `session2-audit` asserts no Qwen option |
| 9 | Local **VideoJev-4B** adapter (on-prem GPU, probability curves, edge-weighted fusion, hysteresis, frame-accurate clips) | `backend/app/adapters/videojev.py`; config `models/videojev-8gb.yaml`; worker `--loop` | Scene 2 pipeline/adapters cards; real numbers in Scene 3 timings card; `eval_results/demo_bundle/` + Admin Benchmarks |
| 10 | Cloud **Gemini 3.5-flash-lite** adapter + audited **3.1-flash-lite** fallback | `backend/app/adapters/gemini.py`; config `.env`/`.env.example`; `scripts/audit_gemini_models.py` | Scene 2 adapters card; Scene 4 model audit; real-task evidence in Admin Benchmarks |
| 11 | Auto-Refine Prompt: default one-click Gemini rewrite, optional custom instruction, editable preview, Apply/Discard, never silent overwrite | New Search → Improve Prompt, “Custom rewrite instruction (optional)”, Improve preview; `POST /api/v1/prompts/refine` | Scene 2 live upload → prompt → Improve preview → Apply (real cached rewrite); backend/frontend prompt tests |
| 12 | Asynchronous search `202 Accepted`, worker queue, staged progress | `POST /api/v1/datasets/:id/searches`; `#/workspace/datasets/:id/searches/:searchId`; `GET /api/v1/searches/:id` | Scene 3 running progressive batch; backend/worker tests |
| 13 | Granular per-video / batch progress + staged steps (queued → running → done/canceled) | Search page steps, progress bar, “1 of 2 videos processed”; job stages API | Scene 3 progress before Cancel; preflight 05 |
| 14 | Cooperative Cancel → Canceled badge/counts → Retry canceled/Restart | Search page Cancel search / Retry canceled; `POST /api/v1/datasets/:id/searches/:id/cancel` and `/retry`; Dataset history row | Scene 3 live Cancel → Canceled → Retry; real GPU cancel+retry measured in Scene 3 card / Scene 4 |
| 15 | Progressive candidate review during an active batch; reload-safe polling | Search → Review ready candidates; `GET /api/v1/searches/:id/candidates`; fresh client reconstructs state | Scene 3 “Partial results ready while the search runs”; Scene 4 long-stress reload note; browser QA progressive tests |
| 16 | Review: server thumbnails, synced blue timeline, zoom/selection, playback | `#/workspace/datasets/:id/searches/:searchId/review`; `GET /api/v1/candidates/:id`, `/thumbnail`, `/clip`, `/media` | Scene 5a live desktop review; preflight 06 |
| 17 | Play selected interval vs Play full context / Proposal preview | Review playback scope buttons and player view toggle | Scene 5a live bounded playback then full-context check; `session2-audit` + review QA |
| 18 | Frame-accurate stepping `-1f`/`+1f`, Set Start / Set End, Frames/Seconds units | Review frame tools and bounds editor; `PUT /api/v1/candidates/:id/annotation` with ETag | Scene 5a live Next Frame ×2, Set Start/End, save; preflight + integration QA |
| 19 | Verdict True Positive / False Positive, notes, reversible Clear, reload persistence | Review Accept/Reject/Clear + note; `PUT/DELETE /api/v1/candidates/:id/annotation` | Scene 5a/5c live saves; backend review tests |
| 20 | Independent per-reviewer annotations `(candidate_id, reviewer_user_id)`, zero cross-annotator leak | Review scoped to caller; Anna and Bruno contexts | Scene 5c Bruno unreviewed / empty note / independent verdict; `session2-audit` + independence tests |
| 21 | Optimistic concurrency: stale Tab B `412 Precondition Failed`, draft preserved | ETag / `If-Match` on annotation; warning “Your draft is preserved” | Scene 5b live 412 with real Tab A save; preflight + review-integrity QA |
| 22 | Mobile 390×844 review: no overflow, touch targets ≥44 px, usable frame/play/verdict controls | Responsive CSS; Review on 390×844 | Scene 5d mobile capture framed inside 1280×720; preflight 08 + `session2-audit` mobile |
| 23 | Admin Benchmarks tab: verified real KPIs, charts, model audit, A/B examples, long stress, historical label, adapter contract, optional local overlay | `#/benchmarks`; `GET /api/v1/admin/benchmarks`; committed `docs/benchmarks/latest_benchmarks_summary.json` | Scene 4 full tab walkthrough; preflight 03 desktop/mobile; unit tests |
| 24 | Plug-and-play adapter evaluation contract: `VLMAdapter` protocol, `scripts/benchmark_kpis.py`, deterministic `kpi_benchmark_v1` JSON schema, extension steps | Admin Benchmarks contract cards; `docs/BENCHMARK_ADAPTER_CONTRACT.md`; `scripts/build_benchmarks_snapshot.py` | Scene 4 contract scroll; Scene 2 adapters card; Admin Benchmarks evidence |
| 25 | Exports: worker-built ZIP per dataset, OpenLABEL 1.0.0 primary + ActivityNet-style JSON + THUMOS-style CSV | `#/export?dataset=:id`; `POST /api/v1/datasets/:id/exports`, `GET /api/v1/exports/:id`, `/download` | Scene 6 live export create → ready THUMOS; zip evidence card from real Session-2 archives |
| 26 | Rejected candidates exported as negatives with clips; unreviewed inclusion chosen explicitly | `label_polarity: "negative"` / `"positive"` / `"unreviewed"`; include_unreviewed toggle | Scene 6 live text + real export verification card; export QA |
| 27 | PII-free archives; latest-`reviewed_at` consolidation; `annotation_count` only; documented note handling | Export worker; `export_verification.json`; ZIP inspection | Scene 6 read-only note + real ZIP facts; `verify-openlabel.py` + Session-2 evidence |
| 28 | Verifier role architectural placeholder only (no full workflow) | Hook comment in `backend/app/services/pipeline.py`; read-only note in Export + admin Dataset views; `frontend/src/lib/verifier.ts` | Scene 6 live Export note; preflight 04/09; `FINAL_MVP_SCOPE_AND_FUTURE_WORK.md` |
| 29 | Real-model smoke, real benchmark bundle, migration evidence, tests and CI | `scripts/smoke_videojev.py`, `eval_results/demo_bundle/`, `docs/evidence/`, `docs/ACCEPTANCE_TEST_REPORT_2026-12.md` | Closing card metrics; Scene 4 historical/label boundary; final release report |
| 30 | Environment/security hygiene: secrets/weights/datasets/videos gitignored, clean tree | `.gitignore`, final security scan | Closing card + final release report; not filmed |

---

## Section B — Pacing & Visual Framing Strategy

**Supervisor feedback applied (Riccardo Rubei):** this is **not** a CRUD/UI tour. A substantial **35–40% of runtime** is dedicated to the **AI/algorithmic pipeline, adapter architecture, real-model results and benchmarking**:

- Scene 2 opens with two designed algorithm cards: the 6-stage VLM pipeline (sliding windows → frame sampling → coarse scoring → edge-weighted fusion + smoothing → hysteresis → boundary refinement) and the adapter contrast (local VideoJev-4B vs cloud Gemini 3.5-flash-lite), before the live Auto-Refine flow.
- Scene 3 overlays a real-timings card: 8 GB RTX 4060 measurements, long 10-min real API+worker stress, 0 OOM, and the explicit not-executed boundary.
- Scene 4 is entirely the Admin Benchmarks tab: 13 real KPI runs, recall/mIoU bars, baseline-vs-improved honest tradeoff, 34-model Gemini audit, raw→refined A/B, long stress, historical label and the plug-and-play evaluation contract.
- Scene 6 closes with the real export verification card (formats, polarity, privacy, verifier placeholder).
- The build manifest records the exact dedicated AI/benchmark seconds and percentage (`ai_algorithm_focus`), computed from the final timeline rather than estimated: **99.3 s = 38.4%** on the final render (see Production record).

**Other pacing/framing rules:**

- **Scene 1 stays crisp: ≤45 s** (title card + access card + real Admin login/Users/reset/invite/membership).
- **Context banners** are injected as a subtle dark pill at top-centre of each recorded context: `[ADMIN — Sign in · 3 roles · single-use links]`, `[ADMIN — Users …]`, `[ADMIN — Dataset → New Search …]`, `[ADMIN — Async batch …]`, `[ADMIN — Admin → Benchmarks …]`, `[ANNA — Tab A · Desktop 1280×720]`, `[ANNA — Tab B (Stale draft)]`, `[BRUNO — Separate annotator context]`, `[MOBILE — 390×844]`, `[INACTIVITY — …]`, `[ADMIN — Export …]`. Viewers can always tell whose browser/context they are watching.
- **Click rings**: an amber ring animates at every pointer-down (mouse or touch) in the recorded contexts; no post-hoc cursor graphics are invented.
- **Mobile framing**: the mobile context is recorded at a real **390×844** viewport; the build step places the phone-sized capture inside a generated 1280×720 framing card (centred phone outline with explanatory side notes), fulfilling “framed on 1280×720” without faking desktop layout.
- **Visual identity**: generated cards use the app's industrial blueprint language — charcoal `#101417`, steel-blue `#7fa4c9`, amber signal `#ffb703`, registration corners, compact monospace labels — so cards and live UI feel like one film.
- **Typography**: 1280×720 30 fps H.264 yuv420p; subtitles bottom-centre, white with dark outline, 21 px libass size, max 2 lines, reading speed validated ≤21 chars/s target; long sentences are split, never crammed.
- **Length target**: ~4–5 minutes; verified against the 3.5–5.5-minute acceptance band; WhatsApp variant must stay ≤15 MB while keeping 1280×720 30 fps and readable burned-in subtitles.

---

## Section C — Scene-by-Scene Script & Exact English Subtitles

Storyboard plan (the actual measured timings, manifest and exact final subtitle cue table are appended in the Production record below; the script wording was tightened during production so each final cue is readable at ≤18.9 chars/s and ≤2 lines):

### Scene 1 — Intro Card & Access Control (~36–40 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Title card (8 s) | Generated dark blueprint title: **VLM Annotate — End-to-End Walkthrough**; pills: local VideoJev-4B, cloud Gemini 3.5-flash-lite, Admin Benchmarks/contract, OpenLABEL/ActivityNet/THUMOS. | “VLM Annotate — end-to-end walkthrough.” / “Real VLM proposals, human review and privacy-safe exports.” |
| Access card (8 s) | Generated “Access without shortcuts”: three role columns (Administrator / Dataset Administrator / Annotator) + four safeguards (invites, reset link, 2 h inactivity, independent rows). | “Three global roles; dataset membership decides what each annotator can open.” / “Single-use invites and reset links; a 2-hour inactivity timeout signs users out safely.” |
| Live Admin login | Banner `[ADMIN — Sign in · 3 roles · single-use links]`; type `demo-admin@example.test` / password, click **Sign in**, land on Datasets. | “Enforced sign-in with three global roles: Administrator, Dataset Administrator, Annotator.” |
| Users + reset modal | Open **Users**, click Anna's **Reset password**; single-use reset link modal (expires 30 minutes, shown once, no email sent). | “Admin signs in; Users lists invites, roles and single-use reset links.” / “A reset link is shown once, expires in 30 minutes and revokes old sessions.” |
| Invite dialog + membership | Click **Invite user**, show invitation dialog, close; navigate to dataset showing Anna + Bruno membership. | “Single-use invites create Anna and Bruno as independent annotators — no shared accounts.” / “Dataset membership scopes visibility; no mail transport, links are shared out of band.” |

### Scene 2 — AI Pipeline, Adapters & Default Auto-Refine Prompt (~55–60 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Pipeline card (19 s) | Generated 6-stage flow + deterministic KPI strip + honest baseline/improved note. | “A prompt becomes temporal candidates: slide 30-second windows every 20 seconds.” / “Sample frames, score each window with a VLM, then fuse overlap onto a 0.5-second grid.” / “Edge-weighted smoothing plus hysteresis with min_event_score keeps recall-first intervals.” / “Boundary refinement turns candidates into frame-accurate clips for human verification.” |
| Adapters card (12 s) | Side-by-side local VideoJev-4B (on-prem, curves, 0 OOM) vs cloud Gemini 3.5-flash-lite (JSON, audited fallback); VLMAdapter interface strip; explicit mock boundary. | “VideoJev-4B runs locally: probability curves; no video leaves the machine.” / “Gemini 3.5-flash-lite sends downscaled frame batches; 3.1-flash-lite is the audited fallback.” / “One VLMAdapter contract: name, version, requires_gpu, is_available() and propose().” |
| Dataset upload | `[ADMIN — Dataset → New Search · explicit mock adapter]`; upload the real **40 s cooking clip** as `demo_short_40s.mp4`; watch upload progress/row. | “Upload the real 40-second clip; this UI run uses the explicitly synthetic mock detector.” |
| New Search + mock/Qwen | Click **New search**; selector shows `mock` default, **no Qwen**; amber mock warning explicitly says random synthetic placeholders. | “Mock is labelled random placeholders, never AI detection; Qwen is gone from the selector.” |
| Auto-Refine Prompt | Fill raw prompt (`add salt rice wine soy sauce and corn starch to a bowl and mix`), expand **Custom rewrite instruction**, type instruction; click **Improve prompt**; cached real Session-2 Gemini rewrite appears; hold preview; click **Apply to prompt**; raw prompt is replaced with the real refined prompt `add salt, rice wine, soy sauce, and corn starch to a bowl and mix them together`. | “Improve Prompt sends the raw prompt through the auto-refine path — one click, optional custom instruction.” / “A real cached Session-2 Gemini rewrite is previewed; edit it, apply it or discard it.” / “Applied: it keeps every ingredient and the mixing action. The user stays in control.” |

### Scene 3 — Async Queue, Granular Progress, Progressive Streaming, Job Controls & Real Timings (~32–40 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Progressive search | `[ADMIN — Async batch · progressive progress · Cancel → Restart]`; open seeded progressive search (1 of 2 processed) showing staged steps, progress bar, “Partial results ready while the search runs” and **Review ready candidates**. | “Async search: candidates from finished videos are reviewable while other videos still run.” |
| Cancel → Canceled → Retry | Click **Cancel search** → **Search canceled** + Canceled chip; hold; click **Retry canceled** → queued again. | “Cancel search stops queued work; state becomes Canceled with explicit counts.” / “Retry canceled puts the remaining videos back on the worker queue — no stuck jobs.” / “The same controls drive real GPU jobs; reloading reconnects to server state.” |
| Real timings card (12 s) | 4 metric tiles: Gemini 5–17 s; VideoJev 40 s demo 386 s incl. 250 s cold load; long_10min 334.9 s job, peak 7,556.76 MB, 0 OOM; cooperative cancel→retry→done 10.8 s. Notes: warm/cold caveat + not-executed boundary. | “Real GPU evidence: 40 s demo took 386 s total, including a 250 s first-process load.” / “Long 10-minute real API+worker search: 334.9 s job time, 7,556.76 MB peak VRAM, zero OOM.” / “Live Gemini returned in 5–17 s per clip: no local load or VRAM, but API quota-bound.” / “Full 53-video rerun and 20/30-minute runs were not executed; 2026-12-04 stays historical.” |

### Scene 4 — Admin Benchmarks Tab & Real-Model KPI Evidence (~35–40 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Overview + KPI table | `[ADMIN — Admin → Benchmarks · verified real evidence, read-only]`; open sidebar **Benchmarks**; view 4 overview cards + 13-row real KPI table. | “Admin → Benchmarks is read-only, admin-only, and served from a small committed snapshot.” / “13 verified real KPI runs: VideoJev baseline, improved and refined; live Gemini raw and refined.” |
| Recall/mIoU bars + tuning | Scroll to charts; then the amber **Baseline vs improved — open tuning decision** notice. | “Exact numbers sit beside every bar: R@IoU.3/.5, mIoU, CCR, false positives and VRAM.” / “Honest boundary: baseline matched or beat improved on all three real Session-2 clips.” |
| Model audit + historical | Scroll to 34-model Gemini audit (3.5-lite primary, 3.1-lite fallback) and clearly labelled **HISTORICAL REFERENCE ONLY — not regenerated** 2026-12-04 table. | “34 Gemini models listed; 3.5-flash-lite primary, 3.1-flash-lite audited fallback.” / “The 2026-12-04 53-video result is clearly labelled historical reference — not regenerated.” |
| Raw vs refined A/B + long stress | Scroll to 4 real A/B example cards; then long 10-min stages, measured behaviour and cold-load caveat. | “Raw vs auto-refined: demo Gemini gained +0.690 IoU; other clips were neutral or mixed.” / “Long stress: 30 coarse + 7 refine windows, best IoU 0.467, plus two honest false positives.” |
| Plug-and-play contract | Scroll to adapter protocol table, `scripts/benchmark_kpis.py` CLI block, extension steps and KPI JSON schema. | “Plug-and-play contract: adapter protocol, benchmark_kpis.py CLI and KPI JSON schema.” / “A future model still needs an adapter and runner branch; nothing auto-registers by itself.” |

### Scene 5 — Precision Clip Reviewer, Multi-Tab/Multi-User Protection & Mobile (~55–65 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Anna Tab A desktop (`[ANNA — Tab A · Desktop 1280×720]`) | Open Accepted candidate: server thumbnails, synced blue timeline, loaded video; click **Play selected interval**; then **Play full context**; pause; **Next Frame** ×2; **Set Start = Current Frame**; **Set End = Current Frame**; edit note; **Keep accepted (A)**; saved. | “Anna opens her accepted candidate: server thumbnails and synced timeline.” / “Play selected interval bounds playback to the candidate proposal.” / “Play full context checks surrounding action; Proposal preview switches the view.” / “Frame stepping with -1f / +1f and Set Start / Set End use the video's real FPS.” / “Bounds snap to frame edges; annotation bounds stay separate from model proposal.” / “Note and verdict save and persist for Anna's own account only.” / “Accepted — one saved decision; Bruno's independent context is next.” |
| Anna Tab B stale (`[ANNA — Tab B (Stale draft)]`) | Type draft note; Tab A saves a newer decision (real API); click **Keep accepted (A)** → `412 Precondition Failed`; “Your draft is preserved” with draft intact. | “Tab B edits a draft while Tab A saves a newer decision for the same reviewer.” / “Tab A saves first; Tab B is now stale and must not overwrite newer work.” / “Submitting stale Tab B returns 412 Precondition Failed.” / “The draft is preserved for comparison; nothing is silently overwritten.” |
| Bruno independent (`[BRUNO — Separate annotator context]`) | Open same candidate: **Unreviewed** tab, empty note; type independent note; **Reject candidate (R)**; saved independently. | “Bruno opens the same candidate in a separate annotator context.” / “He sees unreviewed and an empty note: zero cross-annotator leakage.” / “Bruno saves his own verdict independently; Anna's row stays untouched.” |
| Mobile (`[MOBILE — 390×844]`, framed on 1280×720) | Bruno's mobile review: Rejected tab, own verdict/note; Play selected interval; Next Frame; touch layout visible. | “Mobile 390×844: the same review flow, with no horizontal overflow.” / “Touch targets stay at least 44 px; timeline and notes remain usable.” / “Playback stays bounded and frame stepping remains reachable.” / “Bruno's own rejected verdict appears on mobile — independent per reviewer.” |
| Inactivity (`[INACTIVITY — 2-hour sliding timeout · real 401 notice]`) | Isolated short-timeout sub-run: sign in, idle past timeout, reload → Sign in with banner “You were signed out after 2 hours of inactivity. Sign in again to continue.” | “Sliding inactivity timeout: a short-test instance exercises the real 401 path.” / “After idling past the timeout, the next request is rejected.” / “A readable banner explains the sign-out; sign in again to continue.” |

### Scene 6 — Exports, ML Formats, Verifier Placeholder & Privacy (~30–35 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Export UI | `[ADMIN — Export · OpenLABEL / ActivityNet / THUMOS · verifier placeholder]`; show dataset, OpenLABEL default, ActivityNet/THUMOS radio options, negative-polarity text, mock warning; choose THUMOS CSV; **Create export**; worker builds; reload → **Ready** row; scroll to read-only Verifier note. | “Export: OpenLABEL 1.0.0 primary, plus ActivityNet JSON and THUMOS CSV variants.” / “Rejected candidates stay in every export as label_polarity: negative, with their clips.” / “Unreviewed rows are included only when chosen; mock items are explicitly labelled.” / “The worker builds the archive; Download appears when it is ready.” / “Read-only note: MVP consolidates by latest reviewed_at; Verifier adjudication is a future hook.” / “No verifier workflow ships; independent per-reviewer rows remain the source of truth.” |
| Export evidence card (12 s) | Generated summary of real Session-2 ZIPs: OpenLABEL 3,390,478 B; ActivityNet 3,391,810 B; THUMOS 3,391,086 B; 6 items each; checks list; verifier note. | “Real exports: OpenLABEL 3,390,478 B · ActivityNet 3,391,810 B · THUMOS 3,391,086 B.” / “All three carry final-interval clips, canonical labels and no duplicated action names.” / “No reviewer account PII or emails; only annotation_count travels, with a documented note policy.” / “Verifier stays an honest placeholder; MVP export uses the latest saved decision.” |

### Scene 7 — Closing Summary Card (~14 s)

| Cue / visual | Action | Caption / subtitle (exact script) |
|---|---|---|
| Closing card (14 s) | **Delivered, measured, ready to present.** Stats: 501 backend / 323 frontend / 97 engine / 0 open critical defects. Three delivered highlights + regenerate command + Jan 8 → Jan 12 reminder. | “Final MVP: 501 backend, 323 frontend and 97 engine tests pass; zero open critical defects.” / “Real evidence is traceable: Admin Benchmarks, real-model smoke and a verified demo bundle.” / “Run it live, split speaking parts, explain the algorithm — and keep this film as backup.” |

---

## Production record (measured 2026-12-18, final build)

- **Total runtime:** **258.80 s = 4:18.80** (within the ~4–5 min target and 3.5–5.5 min acceptance band).
- **Dedicated AI/algorithm/benchmark focus:** **99.3 s = 38.4%** of runtime (segments: `card_02_adapters`, `card_02_pipeline`, `card_03_timings`, `s2_new_search`, `s4_benchmarks`).
- **Subtitles:** 60 cues, max 2 lines/cue, max reading speed 18.9 chars/s, millisecond SRT at `eval_results/demo_video/vlm_annotate_full_demo.srt`; compact translucent caption band (y=626–720) with white Arial text and dark outline.
- **Recording:** 10 separate Playwright Chromium contexts/frames sets (664 captured JPEG frames; mobile captured at 390×844 and framed inside 1280×720); no Playwright video-recorder build available, so frames were sampled at ~180 ms and encoded with the local bundled ffmpeg; timeline/event timestamps are in `eval_results/demo_video/timeline.json`.
- **Honesty labels:** UI interaction uses explicit mock detections; Auto-Refine preview uses the real cached Session-2 Gemini rewrite; timings/Benchmarks/export-ZIP facts reuse real Session-2 evidence; no 53-video/20-min/30-min rerun claimed.

### Scene timings and scene count

| Scene | Storyboard | Measured duration |
|---|---|---:|
| 1 | Intro card & access control | 38.97 s |
| 2 | AI pipeline, adapters & Auto-Refine Prompt | 54.17 s |
| 3 | Async queue, progress, cancel/restart & real timings | 43.83 s |
| 4 | Admin Benchmarks & real-model evidence | 28.13 s |
| 5 | Precision review, multi-tab/multi-user protection & mobile | 46.87 s |
| 6 | Exports, ML formats, Verifier placeholder & privacy | 30.83 s |
| 7 | Closing summary | 16.00 s |
| **Total** | **7 scenes / 16 film segments** | **258.80 s** |

### Delivered video files (ffprobe verified)

| File | Codec / profile | Geometry | FPS | Duration | Size (MB) | Bytes | SHA-256 |
|---|---|---|---:|---:|---:|---:|---|
| `eval_results/demo_video/vlm_annotate_full_demo_subtitled.mp4` | h264 / High | 1280×720 yuv420p | 30 | 258.80 s | 18.69 | 19600621 | `47bc9aa68eee14e2399ef8ea89c2386fe9dd23d1c96e8f68ed59285ba94a2efe` |
| `eval_results/demo_video/vlm_annotate_full_demo_clean.mp4` | h264 / High | 1280×720 yuv420p | 30 | 258.80 s | 17.45 | 18293539 | `85aae4bcf00ee6ce004170cab4d971a78dc67488b4daa80714c8fed3149e6e10` |
| `eval_results/demo_video/vlm_annotate_full_demo_whatsapp.mp4` | h264 / High | 1280×720 yuv420p | 30 | 258.80 s | 6.86 | 7198205 | `e480de0c728b8332cdaffb796c74ade8d021bcfa479b64d6d1e4d700d042e891` |

Independent `ffprobe` (WSL Ubuntu) output saved at `eval_results/demo_video/ffprobe_final.txt`. Clean variant has **no** burned-in captions (verified frame `qa_frames/verify_clean_check.png`); WhatsApp variant keeps readable captions and is **6.86 MB ≤ 15 MB** (verified frame `qa_frames/verify_wa_check.png`). QA frames: 16 across all 7 scenes in `eval_results/demo_video/qa_frames/` plus 3 format-verification frames; inspected visually.

### Complete millisecond subtitle cue table (final SRT)

| # | Start | End | Lines/speed | Subtitle |
|---:|---|---|---|---|
| 1 | 285 ms | 4560 ms | 1 line(s), 8.9 cps | VLM Annotate — end-to-end walkthrough. |
| 2 | 4750 ms | 9215 ms | 1 line(s), 13.0 cps | Real VLM proposals, human review and privacy-safe exports. |
| 3 | 9785 ms | 14060 ms | 2 line(s), 16.8 cps | Three global roles; dataset membership scopes what each annotator opens. |
| 4 | 14250 ms | 18715 ms | 2 line(s), 17.9 cps | Single-use invites and reset links; a 2-hour inactivity timeout signs users out. |
| 5 | 19000 ms | 22098 ms | 1 line(s), 12.3 cps | Admin signs in with enforced accounts. |
| 6 | 22138 ms | 28140 ms | 2 line(s), 11.3 cps | Three global roles: Administrator, Dataset Administrator, Annotator. |
| 7 | 28180 ms | 31980 ms | 1 line(s), 14.2 cps | Reset link: single-use, expires in 30 min, shown once. |
| 8 | 32020 ms | 35293 ms | 1 line(s), 16.8 cps | Invites create Anna and Bruno — independent annotators. |
| 9 | 35333 ms | 38970 ms | 1 line(s), 16.2 cps | Membership scopes visibility; invite links shared manually. |
| 10 | 39490 ms | 45210 ms | 2 line(s), 13.8 cps | A prompt becomes temporal candidates: slide 30-second windows every 20 seconds. |
| 11 | 45470 ms | 51710 ms | 2 line(s), 13.8 cps | Sample frames, score each window with a VLM, then fuse overlap onto a 0.5-second grid. |
| 12 | 51970 ms | 58210 ms | 2 line(s), 14.4 cps | Edge-weighted smoothing plus hysteresis with min_event_score keeps recall-first intervals. |
| 13 | 58470 ms | 64450 ms | 2 line(s), 14.4 cps | Boundary refinement turns candidates into frame-accurate clips for human verification. |
| 14 | 65420 ms | 70070 ms | 2 line(s), 15.9 cps | VideoJev-4B runs locally: probability curves; no video leaves the machine. |
| 15 | 70220 ms | 75170 ms | 2 line(s), 17.8 cps | Gemini 3.5-flash-lite uses downscaled frame batches; 3.1-flash-lite is audited fallback. |
| 16 | 75320 ms | 79764 ms | 2 line(s), 18.0 cps | One VLMAdapter contract: name, version, requires_gpu, is_available(), propose(). |
| 17 | 79970 ms | 84363 ms | 2 line(s), 14.1 cps | Upload the real 40 s clip — mock detections, clearly labelled. |
| 18 | 84403 ms | 89895 ms | 1 line(s), 10.4 cps | No Qwen; one click previews a real cached Gemini rewrite. |
| 19 | 89935 ms | 93140 ms | 1 line(s), 15.9 cps | Apply keeps every ingredient and the mixing action. |
| 20 | 93180 ms | 95746 ms | 1 line(s), 17.9 cps | Progressive review while the batch still runs. |
| 21 | 95786 ms | 99291 ms | 2 line(s), 18.3 cps | Cancel search stops queued work; Canceled shows explicit counts. |
| 22 | 99331 ms | 103774 ms | 1 line(s), 13.1 cps | Retry canceled re-queues remaining videos — no stuck jobs. |
| 23 | 103814 ms | 106970 ms | 1 line(s), 16.2 cps | Reload reconnects; real GPU jobs use the same path. |
| 24 | 107230 ms | 110440 ms | 1 line(s), 18.1 cps | Search returns 202 immediately: one durable job per video. |
| 25 | 110480 ms | 113820 ms | 2 line(s), 18.3 cps | Lease + heartbeat protect jobs; stages persist on the server. |
| 26 | 113860 ms | 116860 ms | 1 line(s), 18.0 cps | Cancel stops queued work; Retry keeps finished videos. |
| 27 | 116980 ms | 119710 ms | 1 line(s), 13.9 cps | Reload rebuilds progress from the API. |
| 28 | 120310 ms | 124390 ms | 2 line(s), 15.0 cps | 40 s demo: 386 s total, including a 250 s first-process load. |
| 29 | 124560 ms | 128810 ms | 1 line(s), 13.9 cps | Long 10-minute search: 334.9 s, 7,556.76 MB peak, zero OOM. |
| 30 | 128980 ms | 132890 ms | 1 line(s), 14.6 cps | Live Gemini: 5–17 s per clip; no local VRAM, quota-bound. |
| 31 | 133060 ms | 136630 ms | 1 line(s), 15.4 cps | 53-video rerun and 20/30-minute runs were not executed. |
| 32 | 136970 ms | 141641 ms | 2 line(s), 16.3 cps | Admin → Benchmarks: read-only, admin-only, served from a committed snapshot. |
| 33 | 141681 ms | 146325 ms | 2 line(s), 16.6 cps | 13 real runs: VideoJev baseline/improved/refined and live Gemini raw/refined. |
| 34 | 146365 ms | 149519 ms | 1 line(s), 18.4 cps | Baseline matched or beat improved on all three real clips. |
| 35 | 149559 ms | 154718 ms | 2 line(s), 15.7 cps | 34 models audited: 3.5-lite primary, 3.1-lite fallback; 2026-12-04 is historical. |
| 36 | 154758 ms | 157557 ms | 1 line(s), 17.5 cps | Raw→refined: demo Gemini +0.690 IoU; clips mixed. |
| 37 | 157597 ms | 161152 ms | 2 line(s), 18.8 cps | Long stress: 30 coarse + 7 refine windows, best IoU 0.467, two FPs. |
| 38 | 161192 ms | 165100 ms | 2 line(s), 17.4 cps | Protocol, benchmark CLI, schema; a new model still needs an adapter. |
| 39 | 165140 ms | 169772 ms | 2 line(s), 13.6 cps | Anna opens her accepted candidate: thumbnails, synced timeline. |
| 40 | 169812 ms | 174117 ms | 2 line(s), 15.8 cps | Play selected interval is bounded; full context checks surroundings. |
| 41 | 174157 ms | 177948 ms | 1 line(s), 15.3 cps | Frame step and Set Start / End snap bounds to real frames. |
| 42 | 177988 ms | 180170 ms | 1 line(s), 14.7 cps | Note and verdict saved for Anna. |
| 43 | 180210 ms | 181920 ms | 1 line(s), 14.6 cps | Tab B edits a draft note. |
| 44 | 181960 ms | 186800 ms | 2 line(s), 13.8 cps | Tab A saves first; stale Tab B gets 412 and its draft is preserved. |
| 45 | 186840 ms | 192725 ms | 2 line(s), 12.2 cps | Bruno opens the same candidate as unreviewed — empty note, zero leakage. |
| 46 | 192765 ms | 195630 ms | 1 line(s), 12.9 cps | Independent rejection and note saved. |
| 47 | 195670 ms | 200195 ms | 2 line(s), 15.0 cps | Mobile 390×844: same review flow, no overflow, touch targets ≥44 px. |
| 48 | 200235 ms | 203100 ms | 1 line(s), 16.8 cps | Bounded playback and frame stepping stay usable. |
| 49 | 203140 ms | 208330 ms | 2 line(s), 14.5 cps | Short-timeout sub-run: idle past the test window, next request returns 401. |
| 50 | 208370 ms | 211970 ms | 1 line(s), 14.7 cps | Readable banner explains the sign-out; sign in again. |
| 51 | 212010 ms | 214337 ms | 1 line(s), 18.9 cps | Export: OpenLABEL plus ActivityNet / THUMOS. |
| 52 | 214377 ms | 222840 ms | 2 line(s), 8.3 cps | Rejected candidates export as negatives; worker builds the THUMOS ZIP. |
| 53 | 222880 ms | 227800 ms | 2 line(s), 15.7 cps | Read-only Verifier note: latest reviewed_at wins; no verifier workflow ships. |
| 54 | 228250 ms | 232000 ms | 2 line(s), 17.9 cps | Real exports: OpenLABEL, ActivityNet and THUMOS ZIPs, 3.39 MB each. |
| 55 | 232150 ms | 235860 ms | 2 line(s), 18.1 cps | All carry final clips, canonical labels, no duplicate action names. |
| 56 | 235900 ms | 239350 ms | 2 line(s), 18.0 cps | No account PII; only annotation_count; note policy documented. |
| 57 | 239500 ms | 242500 ms | 1 line(s), 17.0 cps | Verifier stays a placeholder; latest decision wins. |
| 58 | 243120 ms | 248120 ms | 2 line(s), 18.0 cps | Final MVP: 501 backend, 323 frontend and 97 engine tests pass; zero open critical defects. |
| 59 | 248240 ms | 253360 ms | 2 line(s), 17.6 cps | Real evidence is traceable: Admin Benchmarks, real-model smoke and a verified demo bundle. |
| 60 | 253520 ms | 258480 ms | 2 line(s), 17.7 cps | Run it live, split speaking parts, explain the algorithm — and keep this film as backup. |
